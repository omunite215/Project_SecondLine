"""KG-13 decorators for the agent's two ports. They measure and tag; they never change an input, an output or a
retry decision, so a run behaves identically with telemetry on or off (asserted in test_kg_13_observability)."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry.trace import Span, StatusCode

from sl_agent.llm import LlmClient, LlmReply, ModelUnavailable
from sl_agent.obs import Telemetry
from sl_agent.obs.cost import CostLedger, micro_usd
from sl_agent.toolclient import ToolClient, ToolResult

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_DECISIONS = frozenset({"ALLOW", "DENY", "REVIEW_REQUIRED"})


def _ms(t0: float, clock: Callable[[], float]) -> float:
    return (clock() - t0) * 1000.0


class InstrumentedLlm:
    def __init__(
        self,
        inner: LlmClient,
        tel: Telemetry,
        cost: CostLedger,
        *,
        run_id: str,
        controls: str,
        parent: otel_context.Context,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.inner = inner
        self.settings = inner.settings
        # KG-10 S7 (review #122): pass the spend meter through, so run_agent still finds `meter` on the wrapped
        # client and records `usage_cost`; the wrapper adds no usage of its own.
        self.meter = getattr(inner, "meter", None)
        self._tel, self._cost, self._parent, self._clock = tel, cost, parent, clock
        self._run_id, self._controls = run_id, controls

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply:
        m, model = self._tel.metrics, self.settings.model
        base = {"model": model, "controls": self._controls}
        with self._tel.tracer.start_as_current_span(
            "llm.call",
            context=self._parent,
            attributes={"run_id": self._run_id, "model": model, "step": name, "controls": self._controls},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            t0 = self._clock()
            try:
                reply = self.inner.complete(messages, schema, name)
            except ModelUnavailable:
                retries = self.settings.max_retries
                self._cost.llm_retries += retries
                self._cost.llm_failures += 1
                m.llm_latency.record(_ms(t0, self._clock), {**base, "step": name, "outcome": "unavailable"})
                m.llm_retries.add(retries, base)
                span.set_attributes(
                    {"outcome": "unavailable", "attempt": retries + 1, "exception.type": "ModelUnavailable"}
                )
                span.set_status(StatusCode.ERROR)
                raise
            prompt = int(reply.usage.get("prompt_tokens", 0))
            completion = int(reply.usage.get("completion_tokens", 0))
            retries = max(0, reply.attempts - 1)
            self._cost.llm_retries += retries
            c = self._cost.add(prompt, completion)
            m.llm_latency.record(_ms(t0, self._clock), {**base, "step": name, "outcome": "ok"})
            m.llm_tokens.add(prompt, {**base, "kind": "prompt"})
            m.llm_tokens.add(completion, {**base, "kind": "completion"})
            m.llm_retries.add(retries, base)  # also 0, so the series exists for every model
            if c is not None:
                m.llm_cost.add(micro_usd(c), base)
            span.set_attributes({"outcome": "ok", "attempt": reply.attempts})
            return reply


class InstrumentedTools:
    def __init__(
        self,
        inner: ToolClient,
        tel: Telemetry,
        *,
        run_id: str,
        controls: str,
        parent: otel_context.Context,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.inner = inner
        self._tel, self._parent, self._clock = tel, parent, clock
        self._run_id, self._controls = run_id, controls

    def _tag_result(self, span: Span, r: ToolResult) -> None:
        span.set_attribute("status", r.status)
        if r.error_code:
            span.set_attribute("error_code", r.error_code)
            span.set_status(StatusCode.ERROR)
        d = r.body.get("decision")
        if isinstance(d, str) and d in _DECISIONS:
            span.set_attribute("decision", d)

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        attrs: dict[str, Any] = {"run_id": self._run_id, "tool": tool, "controls": self._controls}
        aid = args.get("action_id")
        if isinstance(aid, str) and _UUID.match(aid):
            attrs["action_id"] = aid
        m = self._tel.metrics
        # The tool span is current while the inner client runs, so McpToolClient's traceparent names it.
        with self._tel.tracer.start_as_current_span(
            "tool.call", context=self._parent, attributes=attrs, record_exception=False, set_status_on_exception=False
        ) as span:
            t0 = self._clock()
            try:
                r = self.inner.call(tool, args)
            except Exception:
                m.tool_latency.record(
                    _ms(t0, self._clock), {"tool": tool, "outcome": "raised", "controls": self._controls}
                )
                m.tool_calls.add(1, {"tool": tool, "outcome": "raised", "error_code": "", "controls": self._controls})
                span.set_attribute("outcome", "raised")
                span.set_status(StatusCode.ERROR)
                raise
            outcome = "ok" if r.ok else "error"
            m.tool_latency.record(_ms(t0, self._clock), {"tool": tool, "outcome": outcome, "controls": self._controls})
            m.tool_calls.add(
                1, {"tool": tool, "outcome": outcome, "error_code": r.error_code or "", "controls": self._controls}
            )
            span.set_attribute("outcome", outcome)
            self._tag_result(span, r)
            return r
