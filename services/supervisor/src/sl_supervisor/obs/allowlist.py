"""KG-13 span allowlist for the supervisor: the same rules as the agent's copy (sl_agent.obs.allowlist) and OM-17's
`FilteringSpanExporter`, with the supervisor's own bounded tags.

A separate copy, not an import: the supervisor must not depend on the agent package (they are separate services and
images). `test_KG_13_allowlist_shares_om_17_keys_with_the_agent` keeps OM_17_KEYS identical to the agent's.
Every exported span keeps allowlisted attribute keys only, a status code without its description, a fixed
lower-case name, and a Resource reduced to `service.name`. Alert detail text, subjects (break ids), actor ids,
payload hashes and exception messages never leave."""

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
# ... plus the supervisor's bounded tags: event_type is one of EVENT_TYPES or "unknown", invariant is I9–I12,
# condition is off/monitor/full, halted is a bool, alerts is a small int.
SUPERVISOR_KEYS = frozenset({"event_type", "invariant", "condition", "halted", "alerts"})
ALLOWED = OM_17_KEYS | SUPERVISOR_KEYS

SPAN_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,62}$")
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
    return Resource({"service.name": svc} if svc is not None else {})  # not create(): no SDK/host defaults


def filter_span(s: ReadableSpan) -> ReadableSpan:
    return ReadableSpan(
        name=span_name(s.name),
        context=s.context,
        parent=s.parent,
        resource=resource(s.resource),
        attributes=keep(s.attributes),
        events=[Event(event_name(e.name), keep(e.attributes), e.timestamp) for e in s.events],
        links=[Link(link.context, keep(link.attributes)) for link in s.links],
        kind=s.kind,
        status=Status(s.status.status_code),  # the description is often an exception message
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
