"""KG-13 part 2: supervisor observability (§7 §18 NFR-10, REQ-014, MET-09).

- Off unless asked: `configure()` exports over OTLP/HTTP only when `SL_OTLP_ENABLED=true` (OM-17's switch).
  Otherwise the tracer and meter are no-ops.
- Trace: each processed Kafka record gets one `supervisor.process` span that continues the producer's trace from
  the record's W3C `traceparent` header, read next to `sl-ns` (`extract_parent`). tracestate and baggage are never
  read: baggage is attacker-shaped free text. A missing or malformed traceparent starts a fresh root span.
- Metrics, each limited by a View to fixed tag keys:
  supervisor.consumer.lag      histogram ms: event committed_at → processed (every committed event)
  supervisor.detection.delay   histogram ms: event committed_at → alert raised {invariant, condition}
  supervisor.events            counter {outcome: processed | duplicate | unknown_type | error}
  supervisor.alerts            counter {invariant, condition, halted}
  supervisor.missing_ns        counter: records without an `sl-ns` header (alert + stop, KG-11 S8; no DLQ)
  Recorded only when an event commits (KG-11's all-or-nothing rule), except `error` and `missing_ns`.
- Telemetry measures only; it never changes an alert, a halt, an incident or the in-process metrics."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import metrics as otel_metrics
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from sl_supervisor.obs.allowlist import FilteringSpanExporter

SCOPE = "sl_supervisor"
SERVICE = "sl-supervisor"

CONSUMER_LAG = "supervisor.consumer.lag"
DETECTION_DELAY = "supervisor.detection.delay"
EVENTS = "supervisor.events"
ALERTS = "supervisor.alerts"
MISSING_NS = "supervisor.missing_ns"

METRIC_KEYS: dict[str, set[str]] = {
    CONSUMER_LAG: {"condition"},
    DETECTION_DELAY: {"invariant", "condition"},
    EVENTS: {"outcome", "condition"},
    ALERTS: {"invariant", "condition", "halted"},
    MISSING_NS: {"condition"},
}


@dataclass
class SupervisorMetrics:
    meter: otel_metrics.Meter
    consumer_lag: otel_metrics.Histogram = field(init=False)
    detection_delay: otel_metrics.Histogram = field(init=False)
    events: otel_metrics.Counter = field(init=False)
    alerts: otel_metrics.Counter = field(init=False)
    missing_ns: otel_metrics.Counter = field(init=False)

    def __post_init__(self) -> None:
        m = self.meter
        self.consumer_lag = m.create_histogram(CONSUMER_LAG, unit="ms", description="Event commit → processed")
        self.detection_delay = m.create_histogram(DETECTION_DELAY, unit="ms", description="Event commit → alert")
        self.events = m.create_counter(EVENTS, unit="{event}", description="Records by outcome")
        self.alerts = m.create_counter(ALERTS, unit="{alert}", description="Alerts by invariant")
        self.missing_ns = m.create_counter(MISSING_NS, unit="{record}", description="Records without sl-ns")


@dataclass
class Telemetry:
    tracer: trace.Tracer
    metrics: SupervisorMetrics
    _tracer_provider: TracerProvider | None = None
    _meter_provider: MeterProvider | None = None

    @classmethod
    def noop(cls) -> Telemetry:
        return cls(trace.NoOpTracer(), SupervisorMetrics(otel_metrics.NoOpMeter(SCOPE)))

    def shutdown(self) -> None:
        if self._tracer_provider is not None:
            self._tracer_provider.shutdown()
        if self._meter_provider is not None:
            self._meter_provider.shutdown()


def enabled(env: Mapping[str, str]) -> bool:
    return env.get("SL_OTLP_ENABLED", "").strip().lower() == "true"


def configure(
    service_name: str = SERVICE,
    *,
    span_exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
    env: Mapping[str, str] | None = None,
) -> Telemetry:
    """Providers local to this Telemetry (no global state). A passed exporter/reader (tests) turns that signal on;
    otherwise OTLP/HTTP iff SL_OTLP_ENABLED=true. Exported spans always pass the allowlist."""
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
    return Telemetry(tp.get_tracer(SCOPE), SupervisorMetrics(mp.get_meter(SCOPE)), tp, mp)


def _text(v: Any) -> str | None:
    if isinstance(v, bytes):
        try:
            return v.decode("ascii")
        except UnicodeDecodeError:
            return None
    return v if isinstance(v, str) else None


def extract_parent(headers: Mapping[str, Any] | None) -> otel_context.Context:
    """The parent context from a Kafka record's `traceparent` header only. Kafka header values are bytes; anything
    undecodable or malformed yields an empty context (a fresh root span), never an error."""
    tp = _text((headers or {}).get("traceparent"))
    if tp is None:
        return otel_context.Context()
    return TraceContextTextMapPropagator().extract({"traceparent": tp}, context=otel_context.Context())
