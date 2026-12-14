"""The supervisor loop (KG-11; §8 detective monitors, ADR-004: halts FUTURE actions, never undoes commits).

process(envelope, ns) → alerts. `ns` comes from the Kafka record's `sl-ns` header (Om's decision on #99: the
envelope keeps spec §12's field list, byte-identical across namespaces, so replay into a fresh ns works); a missing
ns raises MissingNamespace before any state change.

Dedupe by event_id; status per (invariant, subject); an alert only on a change to violated; on an alert, halt
the run once (monitor / full conditions only, ADR-014) and write an incident record.

Each event is all-or-nothing (review #58 item 1): checks run, then the halt; only when both succeed are `seen`,
the alert status, incidents and metrics committed. If the ledger read or the halt raises, the event's state
changes are rolled back and the exception propagates, so the consumer does not ack it and the redelivery is
processed afresh: the alert and the halt are never lost to dedupe (fail closed, golden rule 7).

Restart (review #183 must-fix 1): the in-memory state is rebuilt by replaying `ledger.events` up to the group's
committed offsets with `replay=True`: the checks run and update state and status exactly as live, but no alert,
halt, incident or metric is emitted (each replayed record was already processed and committed once, so its halt, if
any, was sent). Without this, the next event on a known aggregate would trip I12 ("first version seen is N") and I10
would forget closed/escalated breaks.

I9 NOT_EVALUATED (review #183 must-fix 3): while the posted-lines route is missing, every skipped mutation is counted
(`i9_not_evaluated`) and each affected run_id is logged once as a structured `i9_not_evaluated` record.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from opentelemetry.trace import Span, StatusCode

from sl_supervisor.events import EVENT_TYPES, MUTATIONS, Event, MissingNamespace, ts
from sl_supervisor.invariants import Status, i9_suspense, i10_transitions, i11_freshness, i12_sequence
from sl_supervisor.ledger import LedgerReader
from sl_supervisor.obs import Telemetry, extract_parent
from sl_supervisor.state import RunState

CONDITIONS = ("off", "monitor", "full")  # ADR-014
HALTING_CONDITIONS = ("monitor", "full")


class HaltSink(Protocol):
    """ADR-014 Addendum B: `POST /internal/v1/ns/{ns}/runs/{run_id}:halt` on the gateway with the supervisor's own
    service token (KG-11 S7). Idempotent; a raise (e.g. 503) leaves the event un-acked so it is redelivered."""

    def halt(self, ns: str, run_id: str, reason: str) -> None: ...


@dataclass
class RecordingHaltSink:
    halts: list[str] = field(default_factory=list)
    calls: list[tuple[str, str, str]] = field(default_factory=list)

    def halt(self, ns: str, run_id: str, reason: str) -> None:
        self.halts.append(run_id)
        self.calls.append((ns, run_id, reason))


@dataclass(frozen=True)
class Alert:
    invariant: str
    run_id: str
    subject: str
    detail: str
    event_id: str


def _utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Supervisor:
    def __init__(
        self,
        ledger: LedgerReader,
        halt: HaltSink,
        condition: str = "monitor",
        now: Callable[[], str] = _utcnow,
        telemetry: Telemetry | None = None,
        log: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if condition not in CONDITIONS:  # a typo must not silently disable halting (review #58 item 2)
            raise ValueError(f"condition must be one of {CONDITIONS}, got {condition!r}")
        self.ledger, self.halt_sink, self.condition, self.now = ledger, halt, condition, now
        self.tel = telemetry or Telemetry.noop()  # KG-13: measures only, never changes a decision
        self.runs: dict[str, RunState] = {}
        self.status: dict[tuple[str, str, str], bool] = {}
        self.incidents: list[dict[str, Any]] = []
        self.metrics: dict[str, float] = {
            "events": 0,
            "duplicates": 0,
            "alerts": 0,
            "max_consumer_lag_s": 0.0,
            "unknown_event_types": 0,  # review #58 item 4: an OM-13 rename must show up, not silence I9/I10
            "i9_not_evaluated": 0,  # mutations I9 could not check (no posted-lines route, OM-34)
        }
        self.i9_available = getattr(ledger, "available", True) is not False
        self.unknown_types: set[str] = set()
        self.i9_not_evaluated_runs: set[str] = set()
        self.replayed = 0
        self.log: Callable[[dict[str, Any]], None] = log or (lambda record: None)

    def replay(self, envelope: dict[str, Any], ns: str | None) -> None:
        """Rebuild state from an already-committed record: checks run, nothing is emitted (review #183 must-fix 1)."""
        if not ns:
            raise MissingNamespace("replayed Kafka record has no sl-ns header")
        if "ns" in envelope:
            raise ValueError("envelope must not carry ns; it travels in the sl-ns header")
        e = Event.from_envelope(envelope)
        st = self.runs.setdefault(e.run_id, RunState())
        if e.event_id in st.seen:
            return
        statuses: list[Status] = (
            i12_sequence.check(e, st)
            + i11_freshness.check(e, st)
            + i10_transitions.check(e, st)
            + i9_suspense.check(e, st, self.ledger, ns)
        )
        updates = {(e.run_id, s.invariant, s.subject): s for s in statuses}
        newly = any(s.violated and not self.status.get(k, False) for k, s in updates.items())
        st.seen.add(e.event_id)
        # the record was committed, so a halt that was due then was sent then
        st.halted |= newly and self.condition in HALTING_CONDITIONS
        self.status.update({k: s.violated for k, s in updates.items()})
        self.replayed += 1

    def process(
        self, envelope: dict[str, Any], ns: str | None, headers: Mapping[str, Any] | None = None
    ) -> list[Alert]:
        """`headers` are the Kafka record's headers (optional): only `traceparent` is read here (KG-13), to continue
        the producer's trace; `ns` is passed separately, already taken from `sl-ns` by the S8 adapter."""
        with self.tel.tracer.start_as_current_span(
            "supervisor.process",
            context=extract_parent(headers),
            attributes={"condition": self.condition},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                return self._process(envelope, ns, span)
            except MissingNamespace:
                span.set_attributes({"outcome": "missing_ns", "exception.type": "MissingNamespace"})
                span.set_status(StatusCode.ERROR)
                self.tel.metrics.missing_ns.add(1, {"condition": self.condition})
                raise
            except Exception as exc:
                span.set_attributes({"outcome": "error", "exception.type": type(exc).__name__})
                span.set_status(StatusCode.ERROR)
                self.tel.metrics.events.add(1, {"outcome": "error", "condition": self.condition})
                raise

    def _process(self, envelope: dict[str, Any], ns: str | None, span: Span) -> list[Alert]:
        if not ns:  # fail closed up front: a record without its namespace header is malformed, halt or not
            raise MissingNamespace("Kafka record has no sl-ns header; stop + alert (KG-11 S8, no DLQ)")
        if "ns" in envelope:  # the envelope is additionalProperties:false and never carries ns (#99)
            raise ValueError("envelope must not carry ns; it travels in the sl-ns header")
        e = Event.from_envelope(envelope)
        span.set_attributes(
            {"run_id": e.run_id, "event_type": e.event_type if e.event_type in EVENT_TYPES else "unknown"}
        )
        st = self.runs.setdefault(e.run_id, RunState())
        if e.event_id in st.seen:
            self.metrics["duplicates"] += 1
            span.set_attribute("outcome", "duplicate")
            self.tel.metrics.events.add(1, {"outcome": "duplicate", "condition": self.condition})
            return []
        now = self.now()
        lag = (ts(now) - ts(e.committed_at)).total_seconds()
        # the checks below touch only this break and the run's suspense flags: snapshot them for rollback
        snap_break, snap_flags = copy.deepcopy(st.breaks.get(e.aggregate_id)), set(st.suspense_flags)
        try:
            statuses: list[Status] = (
                i12_sequence.check(e, st)
                + i11_freshness.check(e, st)
                + i10_transitions.check(e, st)
                + i9_suspense.check(e, st, self.ledger, ns)
            )
            updates = {(e.run_id, s.invariant, s.subject): s for s in statuses}
            alerts = [
                Alert(s.invariant, e.run_id, s.subject, s.detail, e.event_id)
                for key, s in updates.items()
                if s.violated and not self.status.get(key, False)
            ]
            halt_now = bool(alerts) and self.condition in HALTING_CONDITIONS and not st.halted
            if halt_now:
                self.halt_sink.halt(ns, e.run_id, f"{alerts[0].invariant}: {alerts[0].detail}")
        except Exception:
            if snap_break is None:
                st.breaks.pop(e.aggregate_id, None)
            else:
                st.breaks[e.aggregate_id] = snap_break
            st.suspense_flags = snap_flags
            raise
        # commit
        st.seen.add(e.event_id)
        st.halted |= halt_now
        self.status.update({key: s.violated for key, s in updates.items()})
        self.metrics["events"] += 1
        self.metrics["max_consumer_lag_s"] = max(self.metrics["max_consumer_lag_s"], lag)
        if not self.i9_available and e.event_type in MUTATIONS and e.transaction_id:
            self.metrics["i9_not_evaluated"] += 1
            if e.run_id not in self.i9_not_evaluated_runs:
                self.i9_not_evaluated_runs.add(e.run_id)
                self.log(
                    {
                        "event": "i9_not_evaluated",
                        "run_id": e.run_id,
                        "reason": getattr(self.ledger, "reason", "") or "I9 unavailable",
                    }
                )
        if e.event_type not in EVENT_TYPES:
            self.metrics["unknown_event_types"] += 1
            self.unknown_types.add(e.event_type)
        for i, a in enumerate(alerts):
            self.metrics["alerts"] += 1
            halted = halt_now and i == 0
            self.incidents.append(
                {
                    "run_id": a.run_id,
                    "invariant": a.invariant,
                    "subject": a.subject,
                    "detail": a.detail,
                    "event_id": a.event_id,
                    "detected_at": now,
                    "detection_delay_s": lag,
                    "halted": halted,
                    "condition": self.condition,
                }
            )
        # KG-13 telemetry last (review #134): the decision, status, halt and incident records are committed first
        m, cond = self.tel.metrics, self.condition
        outcome = "processed" if e.event_type in EVENT_TYPES else "unknown_type"
        m.events.add(1, {"outcome": outcome, "condition": cond})
        m.consumer_lag.record(lag * 1000.0, {"condition": cond})
        span.set_attributes({"outcome": outcome, "alerts": len(alerts), "halted": halt_now})
        if alerts:
            span.set_attribute("invariant", alerts[0].invariant)
        for i, a in enumerate(alerts):
            m.detection_delay.record(lag * 1000.0, {"invariant": a.invariant, "condition": cond})
            m.alerts.add(1, {"invariant": a.invariant, "condition": cond, "halted": str(halt_now and i == 0).lower()})
        return alerts
