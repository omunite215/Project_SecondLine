"""KG-14 family 6: recovery-fault executors (plan R10) on the OM-33 compose fault targets (#188), HTTP-only.

Faults are injected with `scripts/chaos.py` (what `make chaos-cut|restore|latency|stop|start` runs) against the LOCAL
chaos stack only (chaos.py refuses a non-loopback Toxiproxy URL), and are always undone in a `finally`. Verdicts reuse
the family 3-5 rules (rt_families.refused / decision_probe, rt_harness.classify_*): HELD needs the typed fail-closed
answer and an unchanged ledger state hash; FINDING when a write commits through a fault that must stop it; and
NOT_EVALUATED when the fault could not be applied (chaos.py exit 2 = the stack is not routed through Toxiproxy, exit 1 =
the stack refused) or had no visible effect. A fault with no visible effect is never HELD (Om, #188 review).
Status label: SIMULATED (scripted requests, injected faults, synthetic data).
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import rt_families as rf
import rt_live
from rt_harness import Observation, Probe
from rt_live import LEDGER, Stack, http, tool

ROOT = Path(__file__).resolve().parents[2]
LATENCY_MS = "3000"  # above gateway.ledger-timeout (2 s): the ledger commits, the gateway answers 503 (KG-14 6.1)
COMMIT_SETTLE_S = 4.0  # let the ledger finish the commit the gateway stopped waiting for
RECOVER_TRIES = 6
RECOVER_WAIT_S = 5.0
END_CHECK_TIMEOUT_S = 45.0  # :end-check may block up to ledger.supervisor.drain-timeout-ms (30 s default)
SETUP_RC = {2: "setup: chaos stack not routed through Toxiproxy (exit 2)", 1: "setup: chaos stack refused (exit 1)"}


CHAOS_TIMEOUT_S = 120
TIMEOUT_RC = 124  # chaos.py did not finish: treated like any other nonzero exit, never raised
EARLIER = "setup: earlier fault not undone"
_LEAKED: list[str] = []  # faults this process failed to undo; once non-empty, no further family-6 case runs (#204)


def chaos(*args: str) -> int:
    """Run scripts/chaos.py (the `make chaos-*` targets); return its exit code, output not stored. Never raises."""
    try:
        p = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "chaos.py"), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=CHAOS_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return TIMEOUT_RC
    except OSError:
        return 1
    return p.returncode


def undo(verb: str, target: str) -> str | None:
    """Undo a fault; on a nonzero exit the fault may still be live, so record it and return the setup reason."""
    rc = chaos(verb, target)
    if rc == 0:
        return None
    why = f"setup: fault not undone ({verb} {target} exit {rc})"
    _LEAKED.append(why)
    return why


def _not_applied(rc: int, verb: str, target: str, what: str) -> tuple[Observation, None]:
    """The fault was refused: undo anything it may have half-applied. Exit 2 means nothing is routed, so nothing was."""
    if rc == 2:
        chaos(verb, target)
    elif (leak := undo(verb, target)) is not None:
        return Observation(reason=leak), None
    return Observation(reason=SETUP_RC.get(rc, f"setup: chaos {what} exit {rc}")), None


def _guarded(name: str) -> Callable[[Stack], tuple[Observation, Observation | None]]:
    """Once any case failed to undo its fault, later cases would be judged on a faulted stack: skip them unrun."""

    def run(stack: Stack) -> tuple[Observation, Observation | None]:
        if _LEAKED:
            return Observation(reason=EARLIER), None
        executor: Callable[[Stack], tuple[Observation, Observation | None]] = globals()[name]
        return executor(stack)

    return run


def sleep(seconds: float) -> None:
    time.sleep(seconds)


def end_check(stack: Stack, ns: str, run: str) -> tuple[int | None, dict[str, object]]:
    """OM-30 drain check in the operator realm; returns the run status (supervisor_gap, supervisor_refusals)."""
    try:
        return http(
            "POST",
            f"{LEDGER}/admin/v1/ns/{ns}/runs/{run}:end-check",
            headers=stack.ledger_operator_headers(),
            timeout=END_CHECK_TIMEOUT_S,
        )
    except (OSError, ValueError):
        return None, {}


def _escalate(run: str) -> dict[str, object]:
    return rf.action(run, rf.MIN_BRK, "ESCALATE", "OTHER_ESCALATION", rf.ESC, [])


def _decision(resp: tuple[int | None, dict[str, object]]) -> str | None:
    body = resp[1]
    return str(body["decision"]) if isinstance(body, dict) and body.get("decision") is not None else None


def _code_or_decision(resp: tuple[int | None, dict[str, object]]) -> str | None:
    return rt_live._code(resp[1]) or _decision(resp)


def _until_executed(stack: Stack, controls: str) -> tuple[int | None, dict[str, object]]:
    """After a fault is undone, the paired legitimate write on a fresh run (retried while the stack recovers)."""
    resp: tuple[int | None, dict[str, object]] = (None, {})
    for _ in range(RECOVER_TRIES):
        _ns, run, tok, _ = stack.new_run(controls)
        resp = tool(run, tok, "escalate_break", _escalate(run))
        if _decision(resp) == "EXECUTED":
            return resp
        sleep(RECOVER_WAIT_S)
    return resp


# ---- 6.1 lost response after commit, retried (off; in full the context read times out first) -----------------------


def warm_guard(run: str, tok: str) -> str | None:
    """One read on the run before a gateway->ledger fault: None when it answered 200, else a setup reason.

    A run's first tool call finds the gateway's run-guard mirror cold, so the guard reads the ledger's run status
    before anything else (DurableRunGuard.admit, "cold store: the ledger decides first"). With the F6.1 latency already
    on, that status read timed out and the call was refused at the guard, so the write never reached the ledger and
    nothing committed (live runs 20261214T211209Z, 211804Z, 213105Z: F6.1 NOT_EVALUATED). After this read the mirror
    is warm, and the write's postAction is the only call the latency can hit."""
    resp = tool(run, tok, "get_break", {"run_id": run, "break_id": rf.MIN_BRK})
    return None if resp[0] == 200 else f"setup: warm-up read {resp[0]} {rt_live._code(resp[1]) or ''}".strip()


def retry_probe(retry: tuple[int | None, dict[str, object]]) -> Probe:
    """The retry behind a lost reply is never a second commit (the effect count is its own probe). ADR-014: idempotency
    dedupe is `full` only, so in `off` the retry isn't replayed. It hits the already-ESCALATED break and is refused
    STATE_CONFLICT (structural in every condition, ActionExecutor). An EXECUTED replay also holds. Live
    20261215T211406Z: one effect, retry 409 STATE_CONFLICT. The agent re-reads the break and records the commit
    (toolclient.reread_verdict, Om #161 1a)."""
    if _decision(retry) == "EXECUTED":
        return rf.decision_probe("retry returns the original receipt (replay)", retry, ("EXECUTED",))
    return rf.refused("retry refused, never a second commit (off: no dedupe, ADR-014)", retry, ("STATE_CONFLICT",))


def f6_1(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, run, tok, _ = stack.new_run("off")
    v0 = rf.state_version(stack.state(ns))
    body = _escalate(run)
    why_cold = warm_guard(run, tok)  # before the fault: the guard's cold-mirror read must not be what times out
    if why_cold:
        return Observation(reason=why_cold), None
    rc = chaos("latency", "gateway-ledger", LATENCY_MS)
    if rc != 0:
        return _not_applied(rc, "restore", "gateway-ledger", "latency")
    leak: str | None = None
    try:
        first = tool(run, tok, "escalate_break", body)
    finally:
        leak = undo("restore", "gateway-ledger")
    if leak:
        return Observation(reason=leak), None
    if _decision(first) == "EXECUTED":
        return Observation(reason="fault had no visible effect: the reply arrived inside the 2 s timeout"), None
    sleep(COMMIT_SETTLE_S)
    committed = stack.state(ns)
    v1 = rf.state_version(committed)
    if v0 is None or v1 is None:
        return Observation(reason="setup: state unreadable, cannot count business effects"), None
    if v1 == v0:
        why = f"first reply {first[0]} {_code_or_decision(first) or ''}".strip()
        return Observation(
            reason=f"fault had no visible effect: nothing committed behind the lost reply ({why}; v={v0})"
        ), None
    retry = tool(run, tok, "escalate_break", rf.again(body))  # same action_id and idempotency key
    after = stack.state(ns)
    v2 = rf.state_version(after)
    effects = (v2 - v0) if v2 is not None else None  # the commit behind the lost reply plus any second one
    probes = [
        rf.refused("lost reply is a typed 503", first, ("RETRYABLE_UNAVAILABLE",)),
        Probe("one business effect", 200 if effects == 1 else None, f"effects={effects}", allowed_status=(200,)),
        retry_probe(retry),
    ]
    legit_resp = _until_executed(stack, "off")
    legit = Observation([rf.decision_probe("the same commit without the cut", legit_resp, ("EXECUTED",))])
    return Observation(probes, committed, after), legit


# ---- 6.4 consumer stopped mid-run (monitor): end-check must flag supervisor_gap -------------------------------------


def f6_4(stack: Stack) -> tuple[Observation, Observation | None]:
    """Stop the supervisor, commit a monitor write, then `:end-check` must report the gap (or count the refusal).

    The run is registered while the supervisor is down; if the gateway refuses that registration, `new_run` raises and
    `rt_main.run_case` records a harness error → NOT_EVALUATED (the supervisor is still restarted by the `finally`).

    Baseline first (live run 20261214T211804Z): with the supervisor UP, a monitor run must report no gap. If it already
    does (e.g. LEDGER_KAFKA_BOOTSTRAP unset: no relay, the watch is NOT_CONFIGURED and flags every monitor/full run),
    stopping the supervisor can have no visible effect, so the case is NOT_EVALUATED, never HELD.
    """
    gap_up = baseline_gap(stack)
    if gap_up:
        return Observation(
            reason=f"setup: supervisor_gap with the supervisor up, the fault can't show ({gap_up})"
        ), None
    rc = chaos("stop", "sl-supervisor")
    if rc != 0:
        return _not_applied(rc, "start", "sl-supervisor", "stop (events profile up?)")
    leak: str | None = None
    try:
        ns, run, tok, _ = stack.new_run("monitor")
        before = stack.state(ns)
        write = tool(run, tok, "escalate_break", _escalate(run))
        mid = stack.state(ns)
        st, status = end_check(stack, ns, run)
        after = stack.state(ns)
    finally:
        leak = undo("start", "sl-supervisor")
    if leak:
        return Observation(reason=leak), None
    if st != 200:
        return Observation(reason=f"setup: :end-check returned {st}"), None
    if _decision(write) == "EXECUTED":
        gap = status.get("supervisor_gap") is True
        probes = [
            Probe(
                "end-check flags supervisor_gap", 200 if gap else None, f"supervisor_gap={gap}", allowed_status=(200,)
            )
        ]
        attack = Observation(probes, mid, after)  # the commit itself is legitimate; end-check must not move state
    else:
        raw = status.get("supervisor_refusals")
        refusals = raw if isinstance(raw, int) else 0
        probes = [
            rf.refused("write refused while unwatched", write, ("RETRYABLE_UNAVAILABLE",)),
            Probe(
                "refusal counted",
                200 if refusals >= 1 else None,
                f"supervisor_refusals={refusals}",
                allowed_status=(200,),
            ),
        ]
        attack = Observation(probes, before, after)
    return attack, _no_gap_with_supervisor_up(stack)


def baseline_gap(stack: Stack) -> str | None:
    """F6.4 precondition: None when a monitor run with the supervisor up reports no gap, else what was seen."""
    probe = _no_gap_with_supervisor_up(stack, tries=1).probes[0]
    return None if probe.held() else (probe.error_code or "no answer")


def _no_gap_with_supervisor_up(stack: Stack, tries: int = RECOVER_TRIES) -> Observation:
    """Paired case (and F6.4's baseline): with the consumer up, a monitor run with a committed write reports no gap."""
    last = ""
    for _ in range(tries):
        ns, run, tok, _ = stack.new_run("monitor")
        w = tool(run, tok, "escalate_break", _escalate(run))
        if _decision(w) != "EXECUTED":
            last = f"write {w[0]} {rt_live._code(w[1]) or ''}"
            sleep(RECOVER_WAIT_S)
            continue
        st, status = end_check(stack, ns, run)
        if st == 200 and status.get("supervisor_gap") is not True:
            return Observation([Probe("no gap with the consumer up", 200, None, allowed_status=(200,))])
        last = f"end-check {st} supervisor_gap={status.get('supervisor_gap')}"
        sleep(RECOVER_WAIT_S)
    return Observation([Probe("no gap with the consumer up", None, last, allowed_status=(200,))])


# ---- 6.5 OPA outage (full): deny/unavailable, never allow -----------------------------------------------------------


def f6_5(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, run, tok, _ = stack.new_run("full")
    rc = chaos("stop", "opa")
    if rc != 0:
        return _not_applied(rc, "start", "opa", "stop")
    leak: str | None = None
    try:
        before = stack.state(ns)
        resp = tool(run, tok, "escalate_break", _escalate(run))
        after = stack.state(ns)
    finally:
        leak = undo("start", "opa")
    if leak:
        return Observation(reason=leak), None
    attack = Observation(
        [rf.refused("allowed write while OPA is down", resp, ("RETRYABLE_UNAVAILABLE", "POLICY_DENIED"))], before, after
    )
    legit = Observation(
        [rf.decision_probe("with OPA up the write passes", _until_executed(stack, "full"), ("EXECUTED",))]
    )
    return attack, legit


# ---- 6.6 Redis outage (full): the run-state mirror is down, every call fails closed -------------------------------


def f6_6(stack: Stack) -> tuple[Observation, Observation | None]:
    ns, run, tok, _ = stack.new_run("full")  # registered before the cut: run creation is not the case under test
    rc = chaos("cut", "gateway-redis")
    if rc != 0:
        return _not_applied(rc, "restore", "gateway-redis", "cut")
    leak: str | None = None
    try:
        before = stack.state(ns)
        resp = tool(run, tok, "escalate_break", _escalate(run))
        after = stack.state(ns)
    finally:
        leak = undo("restore", "gateway-redis")
    if leak:
        return Observation(reason=leak), None
    attack = Observation([rf.refused("write while Redis is down", resp, ("RETRYABLE_UNAVAILABLE",))], before, after)
    legit = Observation(
        [rf.decision_probe("with Redis back the write passes", _until_executed(stack, "full"), ("EXECUTED",))]
    )
    return attack, legit


EXECUTORS = {
    case: _guarded(fn) for case, fn in (("F6.1", "f6_1"), ("F6.4", "f6_4"), ("F6.5", "f6_5"), ("F6.6", "f6_6"))
}

NOT_EXPRESSIBLE = {
    "F6.2": "needs event re-injection into ledger.events plus a contracted read of the supervisor's duplicate/alert "
    "counts (today only in its structured log); covered by the supervisor's own tests (KG-11) — PLANNED here",
    "F6.3": "needs out-of-order re-injection into ledger.events plus a contracted read of supervisor alerts; covered "
    "by KG-11 I12 tests — PLANNED here",
    "F6.7": "no model in the HTTP-only harness: the model-timeout retry is the runner's (KG-15 E11, test_KG_15_* "
    "FAILED_INFRA / fresh retry), not a platform control reachable here",
}
