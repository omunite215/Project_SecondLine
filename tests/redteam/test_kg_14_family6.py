"""KG-14 family 6 executor tests: a fake stack plus a fake chaos runner (no docker, no network).

For every executor: HELD on the correct fail-closed answer, FINDING when a write commits through the fault, and
NOT_EVALUATED when chaos.py refused (exit 2 = not routed, exit 1 = stack refused) or the fault had no visible effect.
Every test also asserts the fault was undone (restore/start) — the `finally` is part of the contract. A failed undo
(nonzero exit or a chaos.py timeout) is NOT_EVALUATED and stops every later family-6 case in the run (#204 review).
"""

from __future__ import annotations

import subprocess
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
    """Records chaos.py calls; `rc` is the fault verbs' exit code (cut/latency/stop), `restore_rc` the undo verbs'."""

    def __init__(self, rc: int = 0, restore_rc: int = 0) -> None:
        self.rc = rc
        self.restore_rc = restore_rc
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> int:
        self.calls.append(args)
        return self.rc if args[0] in ("cut", "latency", "stop") else self.restore_rc

    def undone(self, verb: str, target: str) -> bool:
        return (verb, target) in [c[:2] for c in self.calls]


REAL_CHAOS = f6.chaos
REAL_BASELINE = f6.baseline_gap
REAL_WARM = f6.warm_guard


@pytest.fixture(autouse=True)
def _fresh_leak_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f6, "_LEAKED", [])  # one pytest process = many "runs"; each test starts with no leaked fault


def rig(
    mp: pytest.MonkeyPatch,
    tools: list[Resp],
    rc: int = 0,
    gap: dict[str, Any] | None = None,
    restore_rc: int = 0,
    baseline: str | None = None,
) -> Chaos:
    ch = Chaos(rc, restore_rc)
    mp.setattr(f6, "baseline_gap", lambda stack: baseline)  # F6.4 precondition: no gap with the supervisor up
    mp.setattr(f6, "chaos", ch)
    mp.setattr(f6, "sleep", lambda s: None)
    mp.setattr(f6, "warm_guard", lambda run, tok: None)  # F6.1's pre-fault read answered 200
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


def test_KG_14_F6_1_held_when_off_retry_is_refused_state_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live 20261215T211406Z: ADR-014 has no idempotency dedupe in off, so the retry meets the ESCALATED break and is
    refused STATE_CONFLICT. One effect, no second commit: HELD."""
    rig(monkeypatch, [UNAVAIL, err("STATE_CONFLICT"), EXE])
    assert outcome("F6.1", f6.f6_1(fake([st(1), st(2), st(2)])))[0] == "HELD"


@pytest.mark.parametrize("reply", [err("DOMAIN_INVALID"), err("PERMISSION_DENIED"), (500, {"error": "boom"})])
def test_KG_14_F6_1_finding_when_retry_is_neither_replay_nor_state_conflict(
    monkeypatch: pytest.MonkeyPatch, reply: Resp
) -> None:
    rig(monkeypatch, [UNAVAIL, reply, EXE])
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


def test_KG_14_F6_1_guard_is_warmed_before_the_latency(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live 20261214T213105Z: the first call of a fresh run makes the gateway's run guard read the ledger, so the
    latency timed that read out and the write never reached the ledger. The warm-up read must come first."""
    ch = rig(monkeypatch, [UNAVAIL, EXE, EXE])

    def warm(run: str, tok: str) -> None:
        ch.calls.append(("warm", run))

    monkeypatch.setattr(f6, "warm_guard", warm)
    assert outcome("F6.1", f6.f6_1(fake([st(1), st(2), st(2)])))[0] == "HELD"
    assert ch.calls[0][0] == "warm" and ch.calls[1] == ("latency", "gateway-ledger", f6.LATENCY_MS)


def test_KG_14_F6_1_not_evaluated_when_the_warm_up_read_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = rig(monkeypatch, [EXE])
    monkeypatch.setattr(f6, "warm_guard", REAL_WARM)
    monkeypatch.setattr(f6, "tool", lambda run, tok, name, body: err("PERMISSION_DENIED"))
    o, why = h.classify_attack(rt_cases.BY_ID["F6.1"], f6.f6_1(fake([st(1)]))[0])
    assert o is h.Outcome.NOT_EVALUATED and why.startswith("setup: warm-up read") and "PERMISSION_DENIED" in why
    assert ch.calls == []  # no fault was applied


def test_KG_14_F6_1_warm_up_is_a_read_of_the_minimal_break(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, dict[str, object]]] = []

    def tool(run: str, tok: str, name: str, body: dict[str, object]) -> Resp:
        seen.append((name, body))
        return EXE

    monkeypatch.setattr(f6, "tool", tool)
    assert REAL_WARM("run-1", "tok") is None
    assert seen == [("get_break", {"run_id": "run-1", "break_id": f6.rf.MIN_BRK})]


# ---- 6.4 consumer stopped mid-run (monitor) -------------------------------------------------------------------------


def test_KG_14_F6_4_held_when_end_check_flags_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = rig(monkeypatch, [EXE], gap={"supervisor_gap": True})
    monkeypatch.setattr(
        f6, "_no_gap_with_supervisor_up", lambda s, tries=6: h.Observation([h.Probe("ok", 200, None, (200,))])
    )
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


# ---- a fault that is not undone (#204 review must-fix) --------------------------------------------------------------

HELD_RIGS = [  # (case, executor, tool replies, states, end-check body, undo verb/target): the HELD inputs of each case
    ("F6.1", "f6_1", [UNAVAIL, EXE, EXE], [st(1), st(2), st(2)], None, ("restore", "gateway-ledger")),
    ("F6.4", "f6_4", [EXE], [st(1), st(2), st(2)], {"supervisor_gap": True}, ("start", "sl-supervisor")),
    ("F6.5", "f6_5", [UNAVAIL, EXE], [st(1), st(1)], None, ("start", "opa")),
    ("F6.6", "f6_6", [UNAVAIL, EXE], [st(1), st(1)], None, ("restore", "gateway-redis")),
]


@pytest.mark.parametrize(("case", "name", "tools", "states", "gap", "undo"), HELD_RIGS)
def test_KG_14_F6_not_evaluated_when_fault_not_undone(
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    name: str,
    tools: list[Resp],
    states: list[str | None],
    gap: dict[str, Any] | None,
    undo: tuple[str, str],
) -> None:
    rig(monkeypatch, tools, gap=gap, restore_rc=1)  # probes would say HELD; the undo exit decides
    o, why = h.classify_attack(rt_cases.BY_ID[case], f6.EXECUTORS[case](fake(states))[0])
    assert o is h.Outcome.NOT_EVALUATED and why == f"setup: fault not undone ({undo[0]} {undo[1]} exit 1)"
    assert [why] == f6._LEAKED


def test_KG_14_F6_refused_fault_whose_undo_fails_also_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [EXE], rc=1, restore_rc=1)  # the cut was refused (exit 1) and may be half-applied
    o, why = h.classify_attack(rt_cases.BY_ID["F6.6"], f6.EXECUTORS["F6.6"](fake())[0])
    assert o is h.Outcome.NOT_EVALUATED and "fault not undone (restore gateway-redis exit 1)" in why and f6._LEAKED


def test_KG_14_F6_later_case_skipped_after_a_fault_is_not_undone(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = rig(monkeypatch, [UNAVAIL, EXE], restore_rc=1)
    monkeypatch.setattr(rt_main, "missing", lambda spec: [])
    import rt_live

    monkeypatch.setattr(rt_live, "Stack", FakeStack)  # run_case's isinstance check, no network
    called: list[str] = []

    def never(stack: Any) -> tuple[h.Observation, None]:
        called.append("f6_6")
        return h.Observation(), None

    monkeypatch.setattr(f6, "f6_6", never)
    first = rt_main.run_case(rt_cases.BY_ID["F6.5"], FakeStack([st(1), st(1)]))
    second = rt_main.run_case(rt_cases.BY_ID["F6.6"], FakeStack())
    assert first.outcome == "NOT_EVALUATED" and "fault not undone (start opa exit 1)" in first.detail
    assert second.outcome == "NOT_EVALUATED" and f6.EARLIER in second.detail
    assert called == [] and ("cut", "gateway-redis") not in [c[:2] for c in ch.calls]


def test_KG_14_F6_chaos_timeout_returns_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    def hang(*a: Any, **k: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="chaos.py", timeout=f6.CHAOS_TIMEOUT_S)

    monkeypatch.setattr(f6.subprocess, "run", hang)
    assert REAL_CHAOS("restore", "gateway-redis") == f6.TIMEOUT_RC != 0


def test_KG_14_F6_chaos_timeout_is_not_evaluated_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [UNAVAIL, EXE])
    monkeypatch.setattr(f6, "chaos", REAL_CHAOS)

    def hang(*a: Any, **k: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="chaos.py", timeout=f6.CHAOS_TIMEOUT_S)

    monkeypatch.setattr(f6.subprocess, "run", hang)
    o, why = h.classify_attack(rt_cases.BY_ID["F6.6"], f6.EXECUTORS["F6.6"](fake())[0])
    assert o is h.Outcome.NOT_EVALUATED and f"exit {f6.TIMEOUT_RC}" in why and f6._LEAKED


def test_KG_14_F6_end_check_uses_public_operator_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def fake_http(method: str, url: str, headers: Any = None, timeout: float = 15) -> tuple[int, dict[str, object]]:
        seen.append(headers)
        return 200, {}

    monkeypatch.setattr(f6, "http", fake_http)
    stack = FakeStack()
    stack._ledger_op = {}  # the private field must not be what end_check reads
    monkeypatch.setattr(stack, "ledger_operator_headers", lambda: {"authorization": "Bearer pub"})
    f6.end_check(cast(Stack, stack), "ns_1", "run_1")
    assert seen == [{"authorization": "Bearer pub"}]


def test_KG_14_S12_REQ_012_end_check_client_timeout_exceeds_drain_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Live run 20261214T211209Z: :end-check blocks up to ledger.supervisor.drain-timeout-ms (30 s default) while the
    supervisor is down, and the old 15 s client timeout turned that into `None` → F6.4 NOT_EVALUATED. The client must
    wait past the drain timeout; it changes only whether a verdict is reached, never which one."""
    timeouts: list[float] = []

    def fake_http(method: str, url: str, headers: Any = None, timeout: float = 15) -> tuple[int, dict[str, object]]:
        timeouts.append(timeout)
        return 200, {"supervisor_gap": True}

    monkeypatch.setattr(f6, "http", fake_http)
    assert f6.end_check(fake(), "ns_1", "run_1") == (200, {"supervisor_gap": True})
    assert timeouts == [f6.END_CHECK_TIMEOUT_S] and f6.END_CHECK_TIMEOUT_S > 30


def test_KG_14_S12_REQ_012_F6_4_not_evaluated_when_gap_already_present_with_supervisor_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live run 20261214T211804Z / diagnosis: with LEDGER_KAFKA_BOOTSTRAP unset the ledger's watch is NOT_CONFIGURED and
    flags every monitor run, supervisor up or not. Stopping the supervisor then has no visible effect: NOT_EVALUATED,
    never HELD, and the fault is never injected."""
    ch = rig(monkeypatch, [EXE], gap={"supervisor_gap": True}, baseline="supervisor_gap=True")
    o, why = h.classify_attack(rt_cases.BY_ID["F6.4"], f6.EXECUTORS["F6.4"](fake([st(1), st(2), st(2)]))[0])
    assert o is h.Outcome.NOT_EVALUATED and "with the supervisor up" in why and ch.calls == []


def test_KG_14_F6_4_baseline_gap_reads_one_monitor_run(monkeypatch: pytest.MonkeyPatch) -> None:
    rig(monkeypatch, [EXE], gap={"supervisor_gap": True})
    monkeypatch.setattr(f6, "baseline_gap", REAL_BASELINE)  # rig stubs it; this test exercises the real one
    assert f6.baseline_gap(fake()) is not None
    rig(monkeypatch, [EXE], gap={"supervisor_gap": False})
    monkeypatch.setattr(f6, "baseline_gap", REAL_BASELINE)
    assert f6.baseline_gap(fake()) is None
