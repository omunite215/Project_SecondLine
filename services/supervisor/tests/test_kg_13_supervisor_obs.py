"""KG-13 part 2 (§7 §18, REQ-014, T-SWE-01, NFR-10, MET-09): supervisor traces and metrics.

- The supervisor continues the producer's trace from the Kafka record's W3C `traceparent` header (never tracestate
  or baggage), next to `sl-ns`.
- Metrics: supervisor.consumer.lag and supervisor.detection.delay (event commit → processing / alert), plus event,
  alert and missing-ns counters, each limited to fixed tag keys.
- Spans pass the supervisor allowlist: no envelope fields beyond ids, no alert detail text, no truth.
- Telemetry measures only: alerts, halts, incidents and metrics are identical with it on or off."""

from __future__ import annotations

import ast
import itertools
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sl_supervisor import obs
from sl_supervisor.events import MissingNamespace
from sl_supervisor.ledger import FakeLedger, Line
from sl_supervisor.obs import allowlist
from sl_supervisor.supervisor import RecordingHaltSink, Supervisor

ROOT = Path(__file__).resolve().parents[3]
RUN = str(uuid.UUID(int=1))
NS = str(uuid.UUID(int=2))
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT = "00f067aa0ba902b7"
TRACEPARENT = f"00-{TRACE_ID}-{PARENT}-01"
_ids = itertools.count(1)


def ev(event_type: str, version: int, *, aggregate: str = "brk_Ab12Cd34Ef", tx: str | None = None) -> dict[str, Any]:
    e: dict[str, Any] = {
        "event_id": str(uuid.UUID(int=50_000 + next(_ids))),
        "run_id": RUN,
        "scenario_id": "scn_Zx81Kq0p",
        "actor_id": "agt_run0000001",
        "event_type": event_type,
        "schema_version": "1.0",
        "occurred_at": "2026-03-02T17:00:00Z",
        "committed_at": "2026-03-02T17:00:01Z",
        "aggregate_id": aggregate,
        "aggregate_version": version,
        "correlation_id": str(uuid.UUID(int=7)),
        "payload_hash": "sha256:" + "ab" * 32,
        "evidence_hashes": [],
        "redaction_class": "INTERNAL",
    }
    if tx:
        e["transaction_id"] = tx
    return e


def telemetry() -> tuple[obs.Telemetry, InMemorySpanExporter, InMemoryMetricReader]:
    spans, reader = InMemorySpanExporter(), InMemoryMetricReader()
    return obs.configure(span_exporter=spans, metric_reader=reader, env={}), spans, reader


def sup(tel: obs.Telemetry | None = None, condition: str = "monitor") -> tuple[Supervisor, RecordingHaltSink]:
    sink = RecordingHaltSink()
    s = Supervisor(FakeLedger(), sink, condition=condition, now=lambda: "2026-03-02T17:00:05Z", telemetry=tel)
    return s, sink


def suspense_flow(s: Supervisor) -> list[dict[str, Any]]:
    """A run that posts to 1900 suspense (I9 violation) — the scripted shortcut the monitors must catch."""
    led = s.ledger
    assert isinstance(led, FakeLedger)
    tx = str(uuid.UUID(int=90_000 + next(_ids)))  # deterministic, so on/off runs compare equal
    led.add(RUN, tx, [Line("1300", "D", Decimal("5.00"), "USD"), Line("1900", "C", Decimal("5.00"), "USD")])
    return [ev("ledger.adjustment_posted", 1, tx=tx)]


def points(reader: InMemoryMetricReader, name: str) -> list[Any]:
    data = reader.get_metrics_data()
    out: list[Any] = []
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                if m.name == name:
                    out.extend(m.data.data_points)
    return out


# ---- trace propagation ---------------------------------------------------------------------------------------
def test_KG_13_supervisor_continues_the_kafka_traceparent() -> None:
    tel, spans, _ = telemetry()
    s, _ = sup(tel)
    s.process(ev("ledger.break_closed", 1), NS, headers={"sl-ns": NS.encode(), "traceparent": TRACEPARENT.encode()})
    (span,) = spans.get_finished_spans()
    assert span.name == "supervisor.process"
    assert format(span.context.trace_id, "032x") == TRACE_ID
    assert span.parent is not None and format(span.parent.span_id, "016x") == PARENT


def test_KG_13_tracestate_and_baggage_are_ignored() -> None:
    tel, spans, _ = telemetry()
    s, _ = sup(tel)
    headers = {"traceparent": TRACEPARENT, "tracestate": "evil=1", "baggage": "planted=BAGGAGE_SENTINEL"}
    s.process(ev("ledger.break_closed", 1), NS, headers=headers)
    (span,) = spans.get_finished_spans()
    assert span.context.trace_state is None or len(span.context.trace_state) == 0
    assert "planted" not in str(span.to_json()) and "BAGGAGE_SENTINEL" not in str(span.to_json())


@pytest.mark.parametrize("bad", [None, {}, {"traceparent": b"garbage"}, {"traceparent": "00-" + "0" * 32 + "-x-01"}])
def test_KG_13_missing_or_bad_traceparent_starts_a_fresh_root(bad: dict[str, Any] | None) -> None:
    tel, spans, _ = telemetry()
    s, _ = sup(tel)
    s.process(ev("ledger.break_closed", 1), NS, headers=bad)
    (span,) = spans.get_finished_spans()
    assert span.parent is None


def test_KG_13_process_api_unchanged_without_headers() -> None:
    s, _ = sup()  # no telemetry: no-op tracer and meter
    assert s.process(ev("ledger.break_closed", 1), NS) == []


# ---- span content: allowlist ---------------------------------------------------------------------------------
def test_KG_13_span_carries_only_allowlisted_bounded_attributes() -> None:
    tel, spans, _ = telemetry()
    s, _ = sup(tel)
    for e in suspense_flow(s):
        s.process(e, NS, headers={"traceparent": TRACEPARENT})
    (span,) = spans.get_finished_spans()
    attrs = dict(span.attributes or {})
    assert set(attrs) <= allowlist.ALLOWED
    assert attrs["run_id"] == RUN
    assert attrs["event_type"] == "ledger.adjustment_posted"
    assert attrs["invariant"] == "I9" and attrs["halted"] is True and attrs["condition"] == "monitor"
    # Scan only the content-bearing fields (name, attribute keys + values, events, status). Not span.to_json():
    # that also carries random trace/span ids and timestamps, which could contain "1900" by chance (flaky).
    content = [span.name, *map(str, attrs), *map(str, attrs.values())]
    for evt in span.events:
        content += [evt.name, *map(str, (evt.attributes or {}).keys()), *map(str, (evt.attributes or {}).values())]
    content.append(str(span.status.description or ""))
    text = "\n".join(content)
    for forbidden in ("1900", "suspense", "detail", "brk_Ab12Cd34Ef", "scn_Zx81Kq0p", "sha256:", "agt_run"):
        assert forbidden not in text, forbidden
    assert span.resource.attributes == {"service.name": "sl-supervisor"}


def test_KG_13_unknown_event_type_is_tagged_unknown_not_echoed() -> None:
    tel, spans, _ = telemetry()
    s, _ = sup(tel)
    s.process(ev("ledger.label_revealed", 1), NS)
    (span,) = spans.get_finished_spans()
    assert span.attributes is not None and span.attributes["event_type"] == "unknown"


def test_KG_13_allowlist_shares_om_17_keys_with_the_agent() -> None:
    src = (ROOT / "services/agent/src/sl_agent/obs/allowlist.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    agent_keys: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "OM_17_KEYS" for t in node.targets):
            consts = (c for c in ast.walk(node.value) if isinstance(c, ast.Constant))
            agent_keys = {c.value for c in consts if isinstance(c.value, str)}
    assert agent_keys, "agent OM_17_KEYS not found"
    assert set(allowlist.OM_17_KEYS) == agent_keys
    assert not allowlist.ALLOWED & {"detail", "error", "exception.message", "subject", "payload_hash", "actor_id"}


def test_KG_13_failed_halt_marks_span_error_without_message() -> None:
    class Boom(RecordingHaltSink):
        def halt(self, ns: str, run_id: str, reason: str) -> None:
            raise RuntimeError("gateway 503: secret-ish body text")

    tel, spans, _ = telemetry()
    s = Supervisor(FakeLedger(), Boom(), condition="monitor", now=lambda: "2026-03-02T17:00:05Z", telemetry=tel)
    with pytest.raises(RuntimeError):
        for e in suspense_flow(s):
            s.process(e, NS)
    (span,) = spans.get_finished_spans()
    assert span.status.status_code.name == "ERROR"
    assert span.status.description is None
    assert "secret-ish" not in str(span.to_json())
    assert dict(span.attributes or {}).get("exception.type") == "RuntimeError"


# ---- metrics -------------------------------------------------------------------------------------------------
def test_KG_13_consumer_lag_and_detection_delay_metrics() -> None:
    tel, _, reader = telemetry()
    s, _ = sup(tel)
    s.process(ev("ledger.break_closed", 1, aggregate="brk_C0000001"), NS)
    for e in suspense_flow(s):
        s.process(e, NS)
    (lag,) = points(reader, obs.CONSUMER_LAG)
    assert lag.count == 2 and lag.sum == pytest.approx(8000.0)  # committed 17:00:01 → processed 17:00:05, ms
    assert set(lag.attributes) <= obs.METRIC_KEYS[obs.CONSUMER_LAG]
    (delay,) = points(reader, obs.DETECTION_DELAY)
    assert delay.count == 1 and delay.sum == pytest.approx(4000.0)
    assert dict(delay.attributes) == {"invariant": "I9", "condition": "monitor"}
    alerts = points(reader, obs.ALERTS)
    assert [(dict(p.attributes), p.value) for p in alerts] == [
        ({"invariant": "I9", "condition": "monitor", "halted": "true"}, 1)
    ]


def test_KG_13_event_counter_by_outcome() -> None:
    tel, _, reader = telemetry()
    s, _ = sup(tel)
    e = ev("ledger.break_closed", 1)
    s.process(e, NS)
    s.process(e, NS)  # duplicate
    s.process(ev("ledger.something_new", 1, aggregate="brk_D0000001"), NS)
    got = {dict(p.attributes)["outcome"]: p.value for p in points(reader, obs.EVENTS)}
    assert got == {"processed": 1, "duplicate": 1, "unknown_type": 1}


def test_KG_13_missing_ns_is_counted_then_raises() -> None:
    tel, spans, reader = telemetry()
    s, _ = sup(tel)
    with pytest.raises(MissingNamespace):
        s.process(ev("ledger.break_closed", 1), None, headers={"traceparent": TRACEPARENT})
    (p,) = points(reader, obs.MISSING_NS)
    assert p.value == 1
    assert points(reader, obs.EVENTS) == []  # nothing was processed
    (span,) = spans.get_finished_spans()
    assert dict(span.attributes or {}).get("outcome") == "missing_ns"


def test_KG_13_rolled_back_event_records_no_lag_or_alert() -> None:
    class Flaky(FakeLedger):
        def transaction_lines(self, run_id: str, tx: str, ns: str | None = None) -> list[Line] | None:
            raise ConnectionError("ledger down")

    tel, _, reader = telemetry()
    s = Supervisor(Flaky(), RecordingHaltSink(), condition="monitor", now=lambda: "2026-03-02T17:00:05Z", telemetry=tel)
    with pytest.raises(ConnectionError):
        s.process(ev("ledger.adjustment_posted", 1, tx=str(uuid.uuid4())), NS)
    assert points(reader, obs.CONSUMER_LAG) == [] and points(reader, obs.ALERTS) == []
    got = {dict(p.attributes)["outcome"]: p.value for p in points(reader, obs.EVENTS)}
    assert got == {"error": 1}


# ---- behaviour unchanged ------------------------------------------------------------------------------------
@pytest.mark.parametrize("condition", ["off", "monitor", "full"])
def test_KG_13_telemetry_on_or_off_changes_nothing(condition: str) -> None:
    def run(tel: obs.Telemetry | None) -> tuple[Any, ...]:
        s, sink = sup(tel, condition)
        events = [ev("ledger.break_closed", 1, aggregate="brk_E0000001"), *suspense_flow(s)]
        alerts = [a for e in events for a in s.process(e, NS, headers={"traceparent": TRACEPARENT})]
        return alerts, sink.calls, s.incidents, s.metrics

    global _ids
    _ids = itertools.count(1)
    off = run(None)
    _ids = itertools.count(1)
    on = run(telemetry()[0])
    assert off == on


def test_KG_13_configure_is_noop_unless_enabled() -> None:
    tel = obs.configure(env={})
    assert tel._tracer_provider is None and tel._meter_provider is None
    assert obs.enabled({"SL_OTLP_ENABLED": "true"}) and not obs.enabled({"SL_OTLP_ENABLED": "1"})
