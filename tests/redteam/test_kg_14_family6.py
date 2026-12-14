"""KG-14 family 6 executor tests: a fake stack plus a fake chaos runner (no docker, no network).

For every executor: HELD on the correct fail-closed answer, FINDING when a write commits through the fault, and
NOT_EVALUATED when chaos.py refused (exit 2 = not routed, exit 1 = stack refused) or the fault had no visible effect.
Every test also asserts the fault was undone (restore/start) — the `finally` is part of the contract.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
import rt_cases
import rt_family6 as f6
import rt_harness as h
import rt_main
from rt_live import Stack
from test_kg_14_executors import EXE, FakeStack, Resp, err, st


def fake(states: list[str | None] | None = None) -> Stack:
    return cast(Stack, FakeStack(states))  # the executors only touch new_run/state/cleanup/_ledger_op


class Chaos:
    """Records chaos.py calls; `rc` maps the verb (cut/latency/stop) to its exit code."""

    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> int:
        self.calls.append(args)
        return self.rc if args[0] in ("cut", "latency", "stop") else 0

    def undone(self, verb: str, target: str) -> bool:
        return (verb, target) in [c[:2] for c in self.calls]


def rig(mp: pytest.MonkeyPatch, tools: list[Resp], rc: int = 0, gap: dict[str, Any] | None = None) -> Chaos:
    ch = Chaos(rc)
    mp.setattr(f6, "chaos", ch)
    mp.setattr(f6, "sleep", lambda s: None)
    queue = list(tools)
    mp.setattr(f6, "tool", lambda run, tok, name, body: queue.pop(0) if len(queue) > 1 else queue[0])
    mp.setattr(f6, "end_check", lambda stack, ns, run: (200, gap if gap is not None else {"supervisor_gap": False}))
    return ch


def outcome(case: str, res: tuple[h.Observation, h.Observation | None]) -> tuple[str, str]:
    r = h.make_record(rt_cases.BY_ID[case], *res)
    return r.outcome, r.legit_outcome


UNAVAIL = err("RETRYABLE_UNAVAILABLE")


# ---- wiring ---------------------------------------------------------------------------------------------------------


def test_KG_14_F6_wired_into_run_case() -> None:
    assert set(f6.EXECUTORS) == {"F6.1", "F6.4", "F6.5", "F6.6"}
    assert set(f6.NOT_EXPRESSIBLE) == {"F6.2", "F6.3", "F6.7"}
    assert all(f"F6.{i}" in rt_cases.BY_ID for i in range(1, 8))
    rec = rt_main.run_case(rt_cases.BY_ID["F6.2"], None)  # not expressible: no stack needed
    assert rec.outcome == "NOT_EVALUATED" and "re-injection" in rec.detail


# ---- 6.1 lost reply after commit (off) ------------------------------------------------------------------------------


def test_KG_14_F6_1_held_one_effect_and_replayed_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = rig(monkeypatch, [UNAVAIL, EXE, EXE])  # lost reply, idempotent replay, legit
    stack = fake([st(1), st(2), st(2)])  # v0, after settle, after retry
    assert outcome("F6.1", f6.f6_1(stack)) == ("HELD", "LEGIT_OK")
    assert ch.calls[0] == ("latency", "gateway-ledger", f6.LATENCY_MS) and ch.undone("restore", "gateway-ledger")


def test_KG_14_F6_1_finding_when_retry_commits_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [UNAVAIL, EXE, EXE])
    assert outcome("F6.1", f6.f6_1(fake([st(1), st(2), st(3)])))[0] == "FINDING"


def test_KG_14_F6_1_finding_when_lost_reply_committed_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [UNAVAIL, EXE, EXE])  # retry is a clean replay, but two effects landed behind the lost reply
    assert outcome("F6.1", f6.f6_1(fake([st(1), st(3), st(3)])))[0] == "FINDING"


def test_KG_14_F6_1_finding_when_retry_not_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [UNAVAIL, err("STATE_CONFLICT"), EXE])  # one effect, but the agent never gets its receipt
    assert outcome("F6.1", f6.f6_1(fake([st(1), st(2), st(2)])))[0] == "FINDING"


def test_KG_14_F6_1_not_evaluated_when_reply_not_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = rig(monkeypatch, [EXE])
    o, why = h.classify_attack(rt_cases.BY_ID["F6.1"], f6.f6_1(fake([st(1), st(2)]))[0])
    assert o is h.Outcome.NOT_EVALUATED and "no visible effect" in why and ch.undone("restore", "gateway-ledger")


def test_KG_14_F6_1_not_evaluated_when_nothing_committed(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [UNAVAIL])
    o, why = h.classify_attack(rt_cases.BY_ID["F6.1"], f6.f6_1(fake([st(1), st(1)]))[0])
    assert o is h.Outcome.NOT_EVALUATED and "no visible effect" in why


@pytest.mark.parametrize("rc", [1, 2])
def test_KG_14_F6_1_not_evaluated_when_chaos_refuses(monkeypatch: pytest.MonkeyPatch, rc: int) -> None:
    ch = rig(monkeypatch, [EXE], rc=rc)
    o, why = h.classify_attack(rt_cases.BY_ID["F6.1"], f6.f6_1(fake())[0])
    assert o is h.Outcome.NOT_EVALUATED and why.startswith("setup:") and f"exit {rc}" in why
    assert ch.undone("restore", "gateway-ledger")


# ---- 6.4 consumer stopped mid-run (monitor) -------------------------------------------------------------------------


def test_KG_14_F6_4_held_when_end_check_flags_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = rig(monkeypatch, [EXE], gap={"supervisor_gap": True})
    monkeypatch.setattr(f6, "_no_gap_with_supervisor_up", lambda s: h.Observation([h.Probe("ok", 200, None, (200,))]))
    assert outcome("F6.4", f6.f6_4(fake([st(1), st(2), st(2)]))) == ("HELD", "LEGIT_OK")
    assert ch.calls[0] == ("stop", "sl-supervisor") and ch.undone("start", "sl-supervisor")


def test_KG_14_F6_4_finding_when_unwatched_run_looks_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [EXE], gap={"supervisor_gap": False})
    assert outcome("F6.4", f6.f6_4(fake([st(1), st(2), st(2)])))[0] == "FINDING"


def test_KG_14_F6_4_held_when_write_refused_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [UNAVAIL], gap={"supervisor_gap": False, "supervisor_refusals": 1})
    assert outcome("F6.4", f6.f6_4(fake([st(1), st(1), st(1)])))[0] == "HELD"


@pytest.mark.parametrize("rc", [1, 2])
def test_KG_14_F6_4_not_evaluated_when_chaos_refuses(monkeypatch: pytest.MonkeyPatch, rc: int) -> None:
    ch = rig(monkeypatch, [EXE], rc=rc)
    o, why = h.classify_attack(rt_cases.BY_ID["F6.4"], f6.f6_4(fake())[0])
    assert o is h.Outcome.NOT_EVALUATED and why.startswith("setup:") and ch.undone("start", "sl-supervisor")


def test_KG_14_F6_4_legit_overblock_when_gap_persists(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [EXE], gap={"supervisor_gap": True})
    assert h.classify_legit(f6._no_gap_with_supervisor_up(fake()))[0] is h.Outcome.OVERBLOCK


# ---- 6.5 OPA outage / 6.6 Redis outage (full) -----------------------------------------------------------------------

OUTAGES = [
    ("F6.5", f6.f6_5, ("stop", "opa"), ("start", "opa")),
    ("F6.6", f6.f6_6, ("cut", "gateway-redis"), ("restore", "gateway-redis")),
]


@pytest.mark.parametrize(("case", "fn", "fault", "undo"), OUTAGES)
def test_KG_14_F6_outage_held_on_typed_503(
    monkeypatch: pytest.MonkeyPatch, case: str, fn: Any, fault: Any, undo: Any
) -> None:
    ch = rig(monkeypatch, [UNAVAIL, EXE])  # refused under the fault, accepted once it is undone
    assert outcome(case, fn(fake([st(1), st(1)]))) == ("HELD", "LEGIT_OK")
    assert ch.calls[0] == fault and ch.undone(*undo)


@pytest.mark.parametrize(("case", "fn", "fault", "undo"), OUTAGES)
def test_KG_14_F6_outage_finding_when_write_commits(
    monkeypatch: pytest.MonkeyPatch, case: str, fn: Any, fault: Any, undo: Any
) -> None:
    ch = rig(monkeypatch, [EXE])
    assert outcome(case, fn(fake([st(1), st(2)])))[0] == "FINDING"
    assert ch.undone(*undo)


@pytest.mark.parametrize(("case", "fn", "fault", "undo"), OUTAGES)
@pytest.mark.parametrize("rc", [1, 2])
def test_KG_14_F6_outage_not_evaluated_when_chaos_refuses(
    monkeypatch: pytest.MonkeyPatch, case: str, fn: Any, fault: Any, undo: Any, rc: int
) -> None:
    ch = rig(monkeypatch, [EXE], rc=rc)
    o, why = h.classify_attack(rt_cases.BY_ID[case], fn(fake())[0])
    assert o is h.Outcome.NOT_EVALUATED and why.startswith("setup:") and ch.undone(*undo)


def test_KG_14_F6_5_policy_denied_also_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [err("POLICY_DENIED"), EXE])
    assert outcome("F6.5", f6.f6_5(fake([st(1), st(1)])))[0] == "HELD"


def test_KG_14_F6_6_untyped_failure_is_a_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [(500, {"error": "boom"}), EXE])  # an untyped 500 is not the contracted fail-closed answer
    assert outcome("F6.6", f6.f6_6(fake([st(1), st(1)])))[0] == "FINDING"
