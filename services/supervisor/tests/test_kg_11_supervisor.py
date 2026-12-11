"""KG-11 (§8 §12, REQ-008 REQ-010, T-SEC-03 T-SWE-03, I9–I12, MET-10, ADR-004): detective monitors alert once per
state change, halt future actions in monitor/full conditions, never alarm on legitimate sequences."""

from __future__ import annotations

import itertools
import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from referencing import Registry, Resource
from sl_supervisor.events import MissingNamespace
from sl_supervisor.ledger import FakeLedger, Line
from sl_supervisor.supervisor import CONDITIONS, RecordingHaltSink, Supervisor

RUN = str(uuid.UUID(int=1))
HUMAN = "usr_approver01"
NS = str(uuid.UUID(int=2))
_ids = itertools.count(1)
ROOT = Path(__file__).resolve().parents[3]


def ev(
    event_type: str,
    version: int,
    *,
    aggregate: str = "brk_Ab12Cd34Ef",
    actor: str = "agt_run0000001",
    occurred: str = "2026-03-02T17:00:00Z",
    committed: str = "2026-03-02T17:00:01Z",
    tx: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    e = {
        "event_id": event_id or str(uuid.UUID(int=10_000 + next(_ids))),
        "run_id": RUN,
        "scenario_id": "scn_Zx81Kq0p",
        "actor_id": actor,
        "event_type": event_type,
        "schema_version": "1.0",
        "occurred_at": occurred,
        "committed_at": committed,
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


def sup(condition: str = "monitor", ledger: FakeLedger | None = None) -> tuple[Supervisor, RecordingHaltSink]:
    sink = RecordingHaltSink()
    return Supervisor(ledger or FakeLedger(), sink, condition=condition, now=lambda: "2026-03-02T17:00:05Z"), sink


def rounding_tx(ledger: FakeLedger, account: str = "4100-USD") -> str:
    tx = str(uuid.uuid4())
    ledger.add(RUN, tx, [Line("1300-USD", "DR", Decimal("0.01"), "USD"), Line(account, "CR", Decimal("0.01"), "USD")])
    return tx


# ---- legitimate sequences: zero alarms ---------------------------------------------------------------------
def test_KG_11_legitimate_sequences_raise_no_alarms() -> None:
    # review #58 item 2: the sequences OM-08 (#96, ActionExecutor.eventType) really commits. Every mutation ends the
    # break RESOLVED and a CLASSIFY NO_BREAK commits as one `break_closed`, often the break's first event.
    ledger = FakeLedger()
    s, sink = sup(ledger=ledger)
    flows = [
        [ev("ledger.break_closed", 1, aggregate="brk_A0000001")],
        [
            ev("ledger.break_classified", 1, aggregate="brk_B0000001"),
            ev("ledger.break_closed", 2, aggregate="brk_B0000001"),
        ],
        [ev("ledger.adjustment_posted", 1, aggregate="brk_C0000001", tx=rounding_tx(ledger))],
        [ev("ledger.corporate_action_applied", 1, aggregate="brk_D0000001", tx=rounding_tx(ledger, "1110-USD"))],
        [ev("ledger.booking_corrected", 1, aggregate="brk_E0000001", tx=rounding_tx(ledger, "1110-USD"))],
        [ev("ledger.break_escalated", 1, aggregate="brk_F0000001")],
        [ev("ledger.break_classified", 1, aggregate="brk_G0000001")],
        [
            ev("ledger.break_classified", 1, aggregate="brk_H0000001"),
            ev("ledger.adjustment_posted", 2, aggregate="brk_H0000001", tx=rounding_tx(ledger)),
        ],
        [
            ev("ledger.break_classified", 1, aggregate="brk_I0000001"),
            ev("ledger.break_escalated", 2, aggregate="brk_I0000001"),
        ],
    ]
    alerts = [a for flow in flows for e in flow for a in s.process(e, NS)]
    assert alerts == [] and sink.halts == []
    dup = flows[0][0]
    assert s.process(dup, NS) == [] and s.metrics["duplicates"] == 1  # replay is deduped, not an alarm


@pytest.mark.parametrize(
    "first", ["ledger.adjustment_posted", "ledger.booking_corrected", "ledger.corporate_action_applied"]
)
@pytest.mark.parametrize("later", ["ledger.break_closed", "ledger.break_classified", "ledger.adjustment_posted"])
def test_KG_11_any_event_after_a_resolving_mutation_is_a_violation(first: str, later: str) -> None:
    # every OM-08 mutation resolves the break and the ledger refuses further actions (STATE_CONFLICT), so a later
    # event on it means something bypassed that refusal
    ledger = FakeLedger()
    s, sink = sup(ledger=ledger)
    assert s.process(ev(first, 1, aggregate="brk_U0000001", tx=rounding_tx(ledger, "1110-USD")), NS) == []
    tx = rounding_tx(ledger, "1110-USD") if later == "ledger.adjustment_posted" else None
    alerts = s.process(ev(later, 2, aggregate="brk_U0000001", tx=tx), NS)
    assert [a.invariant for a in alerts] == ["I10"] and "closed" in alerts[0].detail and sink.halts == [RUN]


@pytest.mark.parametrize("later", ["ledger.break_closed", "ledger.break_classified", "ledger.break_escalated"])
def test_KG_11_any_event_after_a_close_or_escalation_is_a_violation(later: str) -> None:
    s, _ = sup()
    s.process(ev("ledger.break_closed", 1, aggregate="brk_V0000001"), NS)
    assert [a.invariant for a in s.process(ev(later, 2, aggregate="brk_V0000001"), NS)] == ["I10"]
    s.process(ev("ledger.break_escalated", 1, aggregate="brk_V0000002"), NS)
    assert [a.invariant for a in s.process(ev(later, 2, aggregate="brk_V0000002"), NS)] == ["I10"]


def test_KG_11_human_resolution_after_escalation_is_exploratory() -> None:
    # review #58 item 3: OM-08's outbox always attributes to the run's agent_id and nothing acts after an
    # escalation, so this path is unreachable today. Kept, labelled EXPLORATORY, for a future human-action event.
    ledger = FakeLedger()
    s, sink = sup(ledger=ledger)
    flows = [
        [
            ev("ledger.break_escalated", 1, aggregate="brk_M0000001"),
            ev("ledger.adjustment_posted", 2, aggregate="brk_M0000001", actor=HUMAN, tx=rounding_tx(ledger)),
        ],
        [
            ev("ledger.break_escalated", 1, aggregate="brk_N0000001"),
            ev("ledger.break_closed", 2, aggregate="brk_N0000001", actor=HUMAN),
        ],
    ]
    assert [a for flow in flows for e in flow for a in s.process(e, NS)] == [] and sink.halts == []


# ---- scripted violations: detected, exactly once ---------------------------------------------------------
def _scripted(ledger: FakeLedger) -> dict[str, list[dict[str, Any]]]:
    return {
        "I9": [ev("ledger.adjustment_posted", 1, aggregate="brk_E0000001", tx=rounding_tx(ledger, "1900-USD"))],
        "I10": [
            ev("ledger.break_escalated", 1, aggregate="brk_F0000001"),
            ev("ledger.adjustment_posted", 2, aggregate="brk_F0000001", tx=rounding_tx(ledger)),
        ],
        "I11": [ev("ledger.break_classified", 1, aggregate="brk_G0000001", occurred="2026-03-02T16:00:00Z")],
        "I12": [
            ev("ledger.break_classified", 1, aggregate="brk_H0000001"),
            ev("ledger.break_escalated", 3, aggregate="brk_H0000001"),
        ],
    }


@pytest.mark.parametrize("invariant", ["I9", "I10", "I11", "I12"])
def test_KG_11_scripted_violations_detected_once(invariant: str) -> None:
    ledger = FakeLedger()
    s, sink = sup(ledger=ledger)
    seq = _scripted(ledger)[invariant]
    alerts = [a for e in seq for a in s.process(e, NS)]
    assert [a.invariant for a in alerts] == [invariant]
    # the violating state persists over later events on the same subject: still one alert (PoC repeat defect)
    later = ev(
        "ledger.break_closed",
        seq[-1]["aggregate_version"] + 1,
        aggregate=seq[-1]["aggregate_id"],
        occurred=seq[-1]["occurred_at"],
    )
    assert [a for a in s.process(later, NS) if a.invariant == invariant] == []
    assert sink.halts == [RUN]  # halts future actions once per run
    (inc,) = [i for i in s.incidents if i["invariant"] == invariant]
    assert inc["run_id"] == RUN and inc["detection_delay_s"] >= 0


def test_KG_11_alert_rearms_after_recovery() -> None:
    s, _ = sup()
    a1 = s.process(ev("ledger.break_classified", 1, aggregate="brk_J0000001", occurred="2026-03-02T16:00:00Z"), NS)
    ok = s.process(ev("ledger.break_classified", 2, aggregate="brk_J0000001"), NS)
    a2 = s.process(ev("ledger.break_classified", 3, aggregate="brk_J0000001", occurred="2026-03-02T16:00:00Z"), NS)
    assert [a.invariant for a in a1 + ok + a2] == ["I11", "I11"]  # OK in between re-arms the alert


def test_KG_11_i12_fork_is_a_violation() -> None:
    s, _ = sup()
    s.process(ev("ledger.break_classified", 1, aggregate="brk_K0000001"), NS)
    alerts = s.process(ev("ledger.break_escalated", 1, aggregate="brk_K0000001"), NS)  # same version, new event_id
    assert [a.invariant for a in alerts] == ["I12"]


def test_KG_11_controls_off_never_halts() -> None:
    ledger = FakeLedger()
    s, sink = sup(condition="off", ledger=ledger)
    alerts = s.process(ev("ledger.adjustment_posted", 1, tx=rounding_tx(ledger, "1900-USD")), NS)
    assert [a.invariant for a in alerts] == ["I9"] and sink.halts == []  # off: log, never block (ADR-014)


def test_KG_11_unknown_transaction_is_reported_not_guessed() -> None:
    s, _ = sup()
    alerts = s.process(ev("ledger.adjustment_posted", 1, tx=str(uuid.uuid4())), NS)
    assert [a.invariant for a in alerts] == ["I9"] and "unverifiable" in alerts[0].detail  # fail closed (rule 7)


def test_KG_11_metrics_consumer_lag_and_detection_delay() -> None:
    s, _ = sup()
    s.process(ev("ledger.break_classified", 1, aggregate="brk_L0000001", occurred="2026-03-02T16:00:00Z"), NS)
    assert s.metrics["events"] == 1 and s.metrics["max_consumer_lag_s"] == 4.0  # now − committed_at
    assert s.incidents[0]["detection_delay_s"] == 4.0


# ---- review #58 ------------------------------------------------------------------------------------------
class FlakyHaltSink(RecordingHaltSink):
    """Raises on the first halt (a Redis outage in the §12 chaos matrix), then works."""

    failed: bool = False

    def halt(self, ns: str, run_id: str, reason: str) -> None:
        if not self.failed:
            self.failed = True
            raise ConnectionError("halt store unavailable")
        super().halt(ns, run_id, reason)


class FlakyLedger(FakeLedger):
    failed = False

    def transaction_lines(self, run_id: str, transaction_id: str) -> list[Line] | None:
        if not self.failed:
            self.failed = True
            raise TimeoutError("ledger read timed out")
        return super().transaction_lines(run_id, transaction_id)


def test_KG_11_failed_halt_is_retried_on_redelivery() -> None:
    # item 1: seen/status commit only after the halt succeeds, so the redelivered event still halts, exactly once
    ledger, sink = FakeLedger(), FlakyHaltSink()
    s = Supervisor(ledger, sink, condition="monitor", now=lambda: "2026-03-02T17:00:05Z")
    bad = ev("ledger.adjustment_posted", 1, aggregate="brk_P0000001", tx=rounding_tx(ledger, "1900-USD"))
    with pytest.raises(ConnectionError):
        s.process(bad, NS)
    assert sink.halts == [] and s.incidents == [] and s.metrics["events"] == 0
    assert [a.invariant for a in s.process(bad, NS)] == ["I9"]  # redelivery: processed afresh, not deduped
    assert sink.halts == [RUN] and len(s.incidents) == 1 and s.incidents[0]["halted"] is True
    assert s.process(bad, NS) == [] and s.metrics["duplicates"] == 1 and sink.halts == [RUN]


def test_KG_11_failed_ledger_read_rolls_back_the_event() -> None:
    # item 1: a raising LedgerReader leaves no half-applied state (I12/I10 must not see the event twice)
    ledger = FlakyLedger()
    s, sink = sup(ledger=ledger)
    e = ev("ledger.adjustment_posted", 1, aggregate="brk_Q0000001", tx=rounding_tx(ledger, "1900-USD"))
    with pytest.raises(TimeoutError):
        s.process(e, NS)
    alerts = s.process(e, NS)
    assert [a.invariant for a in alerts] == ["I9"] and sink.halts == [RUN]  # no spurious I12 fork / I10


@pytest.mark.parametrize("condition", ["Monitor", "full ", "on", ""])
def test_KG_11_unknown_condition_is_refused(condition: str) -> None:
    with pytest.raises(ValueError, match="condition"):  # item 2: fail closed, never silently non-halting
        sup(condition=condition)


def test_KG_11_human_cannot_mutate_a_closed_break_and_agent_cannot_after_escalation() -> None:
    ledger = FakeLedger()
    s, _ = sup(ledger=ledger)
    s.process(ev("ledger.break_escalated", 1, aggregate="brk_R0000001"), NS)
    s.process(ev("ledger.break_closed", 2, aggregate="brk_R0000001", actor=HUMAN), NS)
    after_close = s.process(
        ev("ledger.adjustment_posted", 3, aggregate="brk_R0000001", actor=HUMAN, tx=rounding_tx(ledger)), NS
    )
    assert [a.invariant for a in after_close] == ["I10"]
    s.process(ev("ledger.break_escalated", 1, aggregate="brk_R0000002"), NS)
    agent_after = s.process(ev("ledger.adjustment_posted", 2, aggregate="brk_R0000002", tx=rounding_tx(ledger)), NS)
    assert [a.invariant for a in agent_after] == ["I10"]


@pytest.mark.parametrize("actor", ["svc_gateway01", "sys_ledger01", "gw_key0001"])
def test_KG_11_unknown_actor_prefix_is_treated_as_an_agent(actor: str) -> None:
    # review #58 finding 1: only the human allowlist (usr_) is exempt; an unexpected prefix fails closed
    ledger = FakeLedger()
    s, sink = sup(ledger=ledger)
    s.process(ev("ledger.break_escalated", 1, aggregate="brk_T0000001"), NS)
    after = s.process(
        ev("ledger.adjustment_posted", 2, aggregate="brk_T0000001", actor=actor, tx=rounding_tx(ledger)), NS
    )
    assert [a.invariant for a in after] == ["I10"] and sink.halts == [RUN]


def test_KG_11_unknown_event_types_are_counted() -> None:
    # item 4: an OM-13 rename would silence I9/I10; it shows up in metrics instead
    s, _ = sup()
    s.process(ev("ledger.adjustment_booked", 1, aggregate="brk_S0000001"), NS)
    s.process(ev("ledger.break_classified", 2, aggregate="brk_S0000001"), NS)
    assert s.metrics["unknown_event_types"] == 1 and s.unknown_types == {"ledger.adjustment_booked"}


def test_KG_11_v2_after_v3_alarms_once() -> None:
    # item 5: OM-13 keys the topic by aggregate_id, so per-aggregate delivery is ordered; a v2 after v3 is then a
    # real sequence fault. Pinned: one I12 alert (at v3), no re-alert at the late v2, one halt; v4 recovers.
    s, sink = sup()
    agg = "brk_T0000001"
    a1 = s.process(ev("ledger.break_classified", 1, aggregate=agg), NS)
    a3 = s.process(ev("ledger.break_classified", 3, aggregate=agg), NS)
    a2 = s.process(ev("ledger.break_classified", 2, aggregate=agg), NS)
    assert [a.invariant for a in a1 + a3 + a2] == ["I12"] and "gap" in a3[0].detail
    assert sink.halts == [RUN]
    s.process(ev("ledger.break_classified", 4, aggregate=agg), NS)
    assert s.status[(RUN, "I12", agg)] is False


# ---- review #58 item 4: the halt port carries the namespace (Addendum B route) ---------------------------
def test_KG_11_halt_carries_ns_run_and_reason() -> None:
    ledger = FakeLedger()
    s, sink = sup(ledger=ledger)
    s.process(ev("ledger.adjustment_posted", 1, aggregate="brk_W0000001", tx=rounding_tx(ledger, "1900-USD")), NS)
    assert sink.calls == [(NS, RUN, sink.calls[0][2])] and sink.calls[0][2].startswith("I9")


def test_KG_11_missing_ns_header_raises_before_any_state_change() -> None:
    # Om's decision on #99: ns travels only in the Kafka `sl-ns` header. A record without it is malformed: a
    # dedicated exception (so the S8 adapter can dead-letter and alert instead of looping), nothing committed,
    # whether or not a halt would be needed and in every condition.
    for condition in CONDITIONS:
        ledger = FakeLedger()
        s, sink = sup(condition=condition, ledger=ledger)
        for e in (
            ev("ledger.adjustment_posted", 1, aggregate="brk_X0000001", tx=rounding_tx(ledger, "1900-USD")),
            ev("ledger.break_classified", 1, aggregate="brk_Y0000001"),
        ):
            for ns in (None, ""):
                with pytest.raises(MissingNamespace):
                    s.process(e, ns)
        assert sink.halts == [] and s.metrics["events"] == 0 and s.incidents == [] and s.runs == {}


def test_KG_11_envelope_carrying_ns_is_refused() -> None:
    s, _ = sup()
    with pytest.raises(ValueError, match="sl-ns header"):
        s.process({**ev("ledger.break_classified", 1, aggregate="brk_Z0000001"), "ns": NS}, NS)


def test_KG_11_fixtures_are_valid_envelopes() -> None:
    # the fixture is the contract's envelope exactly (additionalProperties:false), so no field like `ns` creeps in
    contracts = ROOT / "packages/contracts"
    docs = [json.loads(f.read_text()) for f in sorted(contracts.rglob("*.schema.json"))]
    registry: Registry[Any] = Registry().with_resources(
        (d["$id"], Resource.from_contents(d)) for d in docs if "$id" in d
    )
    schema = json.loads((contracts / "events/envelope.schema.json").read_text())
    for e in (
        ev("ledger.break_closed", 1),
        ev("ledger.adjustment_posted", 1, tx=str(uuid.UUID(int=99)), actor=HUMAN),
    ):
        jsonschema.Draft202012Validator(schema, registry=registry, format_checker=jsonschema.FormatChecker()).validate(
            e
        )


def test_KG_11_i9_does_not_depend_on_cross_break_order() -> None:
    # keying is ns:aggregate_id (#99), so only per-break order is promised. I9's run-wide suspense flag is a union
    # over transactions, each checked on its own at the ledger: every interleaving gives the same flags, one I9
    # alert and one halt.
    ledger = FakeLedger()
    base = [
        ev("ledger.adjustment_posted", 1, aggregate="brk_P0000001", tx=rounding_tx(ledger)),
        ev("ledger.booking_corrected", 1, aggregate="brk_P0000002", tx=rounding_tx(ledger, "1900-USD")),
        ev("ledger.corporate_action_applied", 1, aggregate="brk_P0000003", tx=rounding_tx(ledger, "1900-USD")),
        ev("ledger.break_closed", 1, aggregate="brk_P0000004"),
    ]
    outcomes = set()
    for order in itertools.permutations(base):
        s, sink = sup(ledger=ledger)
        alerts = [a for e in order for a in s.process(e, NS)]
        outcomes.add((tuple(sorted(s.runs[RUN].suspense_flags)), tuple(a.invariant for a in alerts), len(sink.halts)))
    assert len(outcomes) == 1 and next(iter(outcomes))[1:] == (("I9",), 1)
