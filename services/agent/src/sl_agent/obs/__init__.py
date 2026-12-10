"""KG-13 observability for the agent (§7 §18 NFR-10, REQ-014, MET-09): OpenTelemetry traces and metrics.

- Off unless asked: `configure()` exports over OTLP/HTTP only when `SL_OTLP_ENABLED=true` (the same switch OM-17
  uses; `make up PROFILES=... obs` sets it). Otherwise every tracer and meter is a no-op.
- Every exported span passes `FilteringSpanExporter` (the OM-17 allowlist), and every metric is limited by a View to
  bounded attribute keys. Prompts, tool arguments, gateway bodies and model text never reach a span or a metric.
- Propagation: `traceparent_headers()` gives the W3C `traceparent` only (never tracestate or baggage) for the agent's
  HTTP call to the MCP adapter. The gateway drops agent trace context by design (OM-17 D4,
  `UntrustedTraceContextFilter`), so agent and gateway traces join on `run_id`, not on a shared trace id.
  The model endpoint never receives trace headers."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import metrics as otel_metrics
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from sl_agent.obs.allowlist import FilteringSpanExporter

SCOPE = "sl_agent"

# Metric names (OTel → Prometheus after the collector: dots become underscores, `ms` → `_milliseconds`,
# counters gain `_total`). MET-09: LLM latency, tokens, cost, retries; tool latency and calls.
LLM_LATENCY = "agent.llm.latency"  # histogram, ms           agent_llm_latency_milliseconds
LLM_TOKENS = "agent.llm.tokens"  # counter {kind}            agent_llm_tokens_total
LLM_COST = "agent.llm.cost.micro_usd"  # counter, integer    agent_llm_cost_micro_usd_total (priced models only)
LLM_RETRIES = "agent.llm.retries"  # counter                 agent_llm_retries_total
TOOL_LATENCY = "agent.tool.latency"  # histogram, ms         agent_tool_latency_milliseconds
TOOL_CALLS = "agent.tool.calls"  # counter                   agent_tool_calls_total

METRIC_KEYS: dict[str, set[str]] = {
    LLM_LATENCY: {"model", "step", "outcome", "controls"},
    LLM_TOKENS: {"model", "kind", "controls"},
    LLM_COST: {"model", "controls"},
    LLM_RETRIES: {"model", "controls"},
    TOOL_LATENCY: {"tool", "outcome", "controls"},
    TOOL_CALLS: {"tool", "outcome", "error_code", "controls"},
}


@dataclass
class AgentMetrics:
    meter: otel_metrics.Meter
    llm_latency: otel_metrics.Histogram = field(init=False)
    llm_tokens: otel_metrics.Counter = field(init=False)
    llm_cost: otel_metrics.Counter = field(init=False)
    llm_retries: otel_metrics.Counter = field(init=False)
    tool_latency: otel_metrics.Histogram = field(init=False)
    tool_calls: otel_metrics.Counter = field(init=False)

    def __post_init__(self) -> None:
        m = self.meter
        self.llm_latency = m.create_histogram(LLM_LATENCY, unit="ms", description="LLM call latency incl. retries")
        self.llm_tokens = m.create_counter(LLM_TOKENS, unit="{token}", description="LLM tokens by kind")
        self.llm_cost = m.create_counter(LLM_COST, unit="{micro_usd}", description="LLM cost, priced models only")
        self.llm_retries = m.create_counter(LLM_RETRIES, unit="{retry}", description="LLM infrastructure retries")
        self.tool_latency = m.create_histogram(TOOL_LATENCY, unit="ms", description="Agent-side tool call latency")
        self.tool_calls = m.create_counter(TOOL_CALLS, unit="{call}", description="Tool calls by outcome")


@dataclass
class Telemetry:
    tracer: trace.Tracer
    metrics: AgentMetrics
    _tracer_provider: TracerProvider | None = None
    _meter_provider: MeterProvider | None = None

    @classmethod
    def noop(cls) -> Telemetry:
        return cls(trace.NoOpTracer(), AgentMetrics(otel_metrics.NoOpMeter(SCOPE)))

    def shutdown(self) -> None:
        """Flush and stop the exporters (end of a CLI run). Safe on a no-op Telemetry."""
        if self._tracer_provider is not None:
            self._tracer_provider.shutdown()
        if self._meter_provider is not None:
            self._meter_provider.shutdown()


def enabled(env: Mapping[str, str]) -> bool:
    return env.get("SL_OTLP_ENABLED", "").strip().lower() == "true"


def configure(
    service_name: str = "sl-agent",
    *,
    span_exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
    env: Mapping[str, str] | None = None,
) -> Telemetry:
    """Build providers local to this Telemetry (no global state, so tests can't leak into each other). Passing an
    exporter or reader (tests) turns that signal on; otherwise OTLP/HTTP is used iff SL_OTLP_ENABLED=true, with the
    standard OTEL_EXPORTER_OTLP_ENDPOINT. Exported spans always pass the allowlist."""
    env = os.environ if env is None else env
    on = enabled(env)
    if span_exporter is None and metric_reader is None and not on:
        return Telemetry.noop()
    res = Resource.create({"service.name": service_name})
    tp = TracerProvider(resource=res)
    if span_exporter is not None:
        tp.add_span_processor(SimpleSpanProcessor(FilteringSpanExporter(span_exporter)))
    elif on:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        tp.add_span_processor(BatchSpanProcessor(FilteringSpanExporter(OTLPSpanExporter())))
    readers: list[MetricReader] = []
    if metric_reader is not None:
        readers.append(metric_reader)
    elif on:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        readers.append(PeriodicExportingMetricReader(OTLPMetricExporter()))
    views = [View(instrument_name=name, attribute_keys=keys) for name, keys in METRIC_KEYS.items()]
    mp = MeterProvider(resource=res, metric_readers=readers, views=views)
    return Telemetry(tp.get_tracer(SCOPE), AgentMetrics(mp.get_meter(SCOPE)), tp, mp)


def traceparent_headers() -> dict[str, str]:
    """The current span's W3C traceparent, and nothing else (no tracestate, no baggage)."""
    carrier: dict[str, Any] = {}
    TraceContextTextMapPropagator().inject(carrier)
    tp = carrier.get("traceparent")
    return {"traceparent": tp} if isinstance(tp, str) else {}
