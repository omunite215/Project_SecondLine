"""KG-13 span allowlist: the Python twin of OM-17's `FilteringSpanExporter` (gateway + ledger, #101).

Every span leaves the agent with allowlisted attribute keys only (span, event and link attributes), a status code
without its description, a name that is a fixed lower-case word (never an id, a URL or free text), and a Resource
reduced to `service.name`. Anything else (a prompt, tool arguments, a gateway body, a token, a truth field, an
exception message) is dropped before export, whoever tagged it. `test_KG_13_allowlist_matches_om_17` keeps the
shared keys in step with the Java copies when #101 is on the branch."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Link, Status

# OM-17's keys (FilteringSpanExporter.ALLOWED), unchanged ...
OM_17_KEYS = frozenset(
    {"run_id", "action_id", "tool", "status", "tx_id", "decision", "method", "uri", "outcome", "exception",
     "exception.type"}
)  # fmt: skip
# ... plus the agent's own bounded tags. No `exception.message`, no `error` (free text), no prompt or argument keys.
AGENT_KEYS = frozenset({"controls", "model", "step", "attempt", "end_reason", "error_code"})
ALLOWED = OM_17_KEYS | AGENT_KEYS

SPAN_NAME = re.compile(r"^(http [a-z]+( /[A-Za-z0-9_{}/:.-]*)?|[a-z][a-z0-9_.-]{0,62})$")
EVENT_NAME = re.compile(r"^[a-z][a-z0-9_.]{0,62}$")
ID_LIKE = re.compile(r"[0-9a-fA-F]{8}-|[0-9a-fA-F]{12,}|[0-9]{6,}")


def span_name(n: str | None) -> str:
    return n if n is not None and SPAN_NAME.match(n) and not ID_LIKE.search(n) else "span"


def event_name(n: str | None) -> str:
    return n if n is not None and EVENT_NAME.match(n) else "event"


def keep(attrs: Mapping[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (attrs or {}).items() if k in ALLOWED}


def resource(r: Resource) -> Resource:
    svc = r.attributes.get("service.name")
    # Resource(...) directly: Resource.create() would add the SDK, host and instance defaults back.
    return Resource({"service.name": svc} if svc is not None else {})


def filter_span(s: ReadableSpan) -> ReadableSpan:
    events = [Event(event_name(e.name), keep(e.attributes), e.timestamp) for e in s.events]
    links = [Link(link.context, keep(link.attributes)) for link in s.links]
    return ReadableSpan(
        name=span_name(s.name),
        context=s.context,
        parent=s.parent,
        resource=resource(s.resource),
        attributes=keep(s.attributes),
        events=events,
        links=links,
        kind=s.kind,
        # The status keeps its code; its description is often an exception message, so it never leaves.
        status=Status(s.status.status_code),
        start_time=s.start_time,
        end_time=s.end_time,
        instrumentation_scope=s.instrumentation_scope,
    )


class FilteringSpanExporter(SpanExporter):
    def __init__(self, delegate: SpanExporter) -> None:
        self.delegate = delegate

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self.delegate.export([filter_span(s) for s in spans])

    def shutdown(self) -> None:
        self.delegate.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.delegate.force_flush(timeout_millis)
