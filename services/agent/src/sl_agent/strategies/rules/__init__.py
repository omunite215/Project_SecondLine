"""Deterministic rules baseline, strategy A (KG-07; §10, §14, REQ-003, T-AI-02, ADR-003). Status: SIMULATED.

`run_rules` resolves a run's breaks with the fixed rules in `patterns`, over the facts in `facts`, through the
same ToolClient port and the same §10 tools as the LLM agent (R1, R2): no LLM, no graph, no checkpointer, no
truth, no factory. It returns the KG-08 RunResult / RunReport / BreakReport unchanged (A12), plus a per-break
`rules_tag` (R9), so the runner (KG-15) and the grader (KG-06) treat it exactly like an LLM arm.

Writes (R6, R7): one proposal per break; a typed denial ⇒ one escalation citing what was read, never a resubmitted
variant; REVIEW_REQUIRED ⇒ poll get_approval_status with the KG-08 A6 backoff; APPROVED ⇒ verify; REJECTED or
EXPIRED ⇒ escalate; RUN_HALTED ends the run. The KG-08 budgets apply (run-level tool calls and active wall time;
per-break writes, escalations and polls). Determinism (R10): breaks, evidence and citations are sorted, ids are
hash-derived, and nothing but the budget clock depends on time.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sl_agent.budgets import BudgetExhausted, Budgets, check_break, check_run, new_counters, spend
from sl_agent.decisions import SCHEMA_VERSION, BreakReport, Decision, EvidenceRef, assemble
from sl_agent.report import RunReport, RunResult
from sl_agent.strategies.rules.facts import Facts, Reader, ReadFailed
from sl_agent.strategies.rules.patterns import QUEUE, Verdict, decide, escalate
from sl_agent.toolclient import (
    COMMITTED,
    NOT_COMMITTED,
    WRITE_TOOL_BY_TYPE,
    WRITE_TOOLS,
    ToolClient,
    ToolResult,
    committed_result,
    reread_args,
    reread_verdict,
)

RULES_VERSION = "kg07/0.1.0"
STATUS_LABEL = "SIMULATED"  # deterministic code, not an LLM
# KG-13 cost block, same keys as obs.cost.CostLedger.record(): the rules arm makes no model calls, so its model
# cost is exactly zero (not "n/a"). Written out here so the arm never imports the LLM-side packages.
NO_MODEL_COST: dict[str, Any] = {
    "status": "SIMULATED (rules arm: no model calls)",
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "llm_retries": 0,
    "llm_failures": 0,
    "usd": "0.000000",
    "price_source": "none: no model calls",
    "note": None,
    "scope": "this invocation",
}
CLOSED = ("CLASSIFIED", "RESOLVED", "ESCALATED")
_SOURCES = ("__init__.py", "facts.py", "patterns.py")


def strategy_code_hash() -> str:
    """R11: sha256 over the rules' source files, recorded in the run report (and by KG-15 in the run manifest as
    `strategy_code_hash`); frozen with the prereg at KG-16."""
    h = hashlib.sha256()
    for name in _SOURCES:
        h.update(name.encode() + b"\0" + (Path(__file__).parent / name).read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


# Review #123: infrastructure retries are the LLM arm's (KG-08 `Deps.tool_retries`, backoff min(2**a, 8) s): the
# same request (same args, so the same idempotency key) is re-sent. Pinned by
# test_KG_07_retry_count_and_backoff_match_the_llm_arm, so the arms see the same outage tolerance (E1).
TOOL_RETRIES = 3
EXECUTE_SALT = 1000  # ADR-021 re-proposal after approval: its own action/idempotency ids, never a fallback's


class _Halted(Exception):
    pass


class _RunBudget(BudgetExhausted):
    """A run-level budget (max_tool_calls, max_tokens, max_wall_s) ran out inside a tool call: the run ends."""

    def __init__(self, budget: str, *, attempts_sent: int) -> None:
        super().__init__(budget)
        self.attempts_sent = attempts_sent


class _Unavailable(Exception):
    """RETRYABLE_UNAVAILABLE survived every retry: an infrastructure failure, never a denial or an outcome."""


class _Run:
    def __init__(
        self,
        tools: ToolClient,
        run_id: str,
        budgets: Budgets,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
    ) -> None:
        self.tools, self.run_id, self.b, self.clock, self.sleep = tools, run_id, budgets, clock, sleep
        self.started = clock()
        self.counters = new_counters(self.started)
        self.trace: list[dict[str, Any]] = []
        self.calls_by_break: dict[str, int] = {}
        self.current: str | None = None

        self.actions: list[dict[str, Any]] = []  # the in-flight break's actions, kept if the run ends mid-break

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        """Same retry rule as the LLM arm, including writes (Om #161 1a, review #162): after RETRYABLE_UNAVAILABLE on
        a write the break is re-read. COMMITTED → recorded, never resubmitted; NOT_COMMITTED → resubmit, same args;
        UNKNOWN → no resubmit, re-read again next attempt; still UNKNOWN when retries run out → _Unavailable."""
        write = tool in WRITE_TOOLS
        must_reread = False
        sent = 0
        for attempt in range(TOOL_RETRIES + 1):
            if must_reread:
                verdict, rr = self._reread_write(tool, args, sent=sent)
                if verdict == COMMITTED and rr is not None:
                    return committed_result(tool, rr)
                if verdict != NOT_COMMITTED:
                    if attempt < TOOL_RETRIES:
                        self.sleep(min(2.0**attempt, 8.0))
                    continue
                must_reread = False
            try:
                check_run(self.b, self.counters, self.clock() - self.started)
            except BudgetExhausted as e:
                # A run-level budget ends the run (review #123). `attempts_sent` tells a caller whether this request
                # already went out, i.e. whether a write may have committed before its response was lost.
                raise _RunBudget(e.budget, attempts_sent=sent) from e
            r = self.tools.call(tool, args)
            sent += 1
            self.counters = spend(self.counters, tool_calls=1)
            if self.current is not None:
                self.calls_by_break[self.current] = self.calls_by_break.get(self.current, 0) + 1
            self.trace.append(
                {
                    "kind": "tool",
                    "tool": tool,
                    "break_id": self.current,
                    "status": r.status,
                    "error_code": r.error_code,
                    "attempt": attempt + 1,
                }
            )
            if r.error_code == "RUN_HALTED":
                raise _Halted
            if r.error_code != "RETRYABLE_UNAVAILABLE":
                return r
            if write and attempt < TOOL_RETRIES:
                verdict, rr = self._reread_write(tool, args, sent=sent)
                if verdict == COMMITTED and rr is not None:
                    return committed_result(tool, rr)
                must_reread = verdict != NOT_COMMITTED
            if attempt < TOOL_RETRIES:
                self.sleep(min(2.0**attempt, 8.0))
        raise _Unavailable(tool)

    def _reread_write(self, tool: str, args: dict[str, Any], *, sent: int) -> tuple[str, ToolResult | None]:
        """One budgeted, traced re-read of a write's break; returns (verdict, re-read result)."""
        ra = reread_args(args)
        rr: ToolResult | None = None
        if ra is not None:
            try:  # the re-read is a tool call like any other: a run budget ends the run here (review #123)
                check_run(self.b, self.counters, self.clock() - self.started)
            except BudgetExhausted as e:
                raise _RunBudget(e.budget, attempts_sent=sent) from e
            rr = self.tools.call("get_break", ra)
            self.counters = spend(self.counters, tool_calls=1)
            if self.current is not None:
                self.calls_by_break[self.current] = self.calls_by_break.get(self.current, 0) + 1
        verdict = reread_verdict(args, rr)
        self.trace.append(
            {
                "kind": "write_reread",
                "tool": tool,
                "break_id": self.current,
                "status": rr.status if rr is not None else None,
                "error_code": rr.error_code if rr is not None else None,
                "verdict": verdict,
                "committed": verdict == COMMITTED,
            }
        )
        return verdict, rr


def _report(
    break_id: str,
    outcome: str,
    *,
    actions: list[dict[str, Any]] | None = None,
    v: Verdict | None = None,
    budget: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    escalation = v is not None and v.type == "ESCALATE"
    return BreakReport(
        break_id=break_id,
        outcome=outcome,
        actions=actions or [],
        cited_evidence=[EvidenceRef(record_id=r, version=n) for r, n in (v.evidence if v else ())],
        uncertainty=None if v is None else ("HIGH" if escalation and v.tag != "SETTLED_STRUCTURED" else "LOW"),
        justification=(f"rule {v.pattern}: {v.note}" if v else note)[:1000],
        missing=[],
        budget=budget,
        rules_tag=v.tag if v else None,  # type: ignore[arg-type]
    ).model_dump()


def _decision(v: Verdict, extra: str = "") -> Decision:
    return Decision(
        type=v.type,  # type: ignore[arg-type]
        reason_code=v.reason_code,
        parameters=v.parameters,
        evidence_refs=[EvidenceRef(record_id=r, version=n) for r, n in v.evidence],
        justification=(f"rules/{v.pattern}: {v.note}{extra}")[:1000],
        uncertainty="LOW",
    )


class _Break:
    """One break: propose → (approval wait) → verify, with at most one fallback escalation after a denial."""

    def __init__(self, run: _Run, f: Facts) -> None:
        self.run, self.f = run, f
        self.work: dict[str, Any] = {"writes": 0, "escalations": 0, "polls": 0}
        self.actions: list[dict[str, Any]] = []
        run.actions = self.actions  # the run reports these if it ends mid-break (halt, outage)

    def resolve(self, v: Verdict) -> dict[str, Any]:
        try:
            outcome, final = self._submit(v)
        except _RunBudget:
            raise  # the run ends on it; run_rules reports this break with its actions (review #123)
        except BudgetExhausted as e:  # a per-break limit: this break stops, the run goes on
            return _report(self.f.break_id, "UNRESOLVED_BUDGET", actions=self.actions, v=v, budget=e.budget)
        return _report(self.f.break_id, outcome, actions=self.actions, v=final)

    def _submit(self, v: Verdict, *, attempt: int = 0) -> tuple[str, Verdict]:
        check_break(self.run.b, self.work, "write")
        if v.type == "ESCALATE":
            check_break(self.run.b, self.work, "escalate")
        action = assemble(
            _decision(v),
            run_id=self.run.run_id,
            break_id=self.f.break_id,
            state_version=self.f.state_version,
            attempt=attempt,
        )
        entry: dict[str, Any] = {
            "type": v.type,
            "reason_code": v.reason_code,
            "idempotency_key": action["idempotency_key"],
            "action_id": action["action_id"],
        }
        try:
            r = self.run.call(WRITE_TOOL_BY_TYPE[v.type], action)
        except (_Unavailable, _Halted, _RunBudget) as e:
            # The write may have committed before the outage (or before the budget stopped its retry): it stays on
            # record with an unknown decision, and the run ends. Never a denial fallback, so a break can't end with
            # a state change *and* an escalation. A budget hit before the first attempt sent nothing: no entry.
            if isinstance(e, _RunBudget) and e.attempts_sent == 0:
                raise
            code = {_Halted: "RUN_HALTED", _Unavailable: "RETRYABLE_UNAVAILABLE"}.get(type(e), "BUDGET_EXHAUSTED")
            self.actions.append({**entry, "status": None, "decision": None, "error_code": code, "receipt_id": None})
            raise
        self.work["writes"] += 1
        if v.type == "ESCALATE":
            self.work["escalations"] += 1
        self.actions.append(
            {
                **entry,
                "status": r.status,
                "decision": r.body.get("decision"),
                "error_code": r.error_code,
                "receipt_id": r.body.get("receipt_id"),
            }
        )
        if r.ok and r.body.get("decision") == "EXECUTED":
            return self._verify(), v
        if r.status == 202 or r.body.get("decision") == "REVIEW_REQUIRED":
            status = self._wait(r.body.get("approval_id"), action["action_id"])
            if status == "APPROVED":
                return self._execute_approved(v, attempt), v
            if status == "PENDING":
                return "PENDING_APPROVAL", v
            code = f"APPROVAL_{status}"
        else:
            code = r.error_code or "UNKNOWN"
        # A denial is information, never permission (§10): escalate once, never resubmit a variant (R7).
        if v.type == "ESCALATE" or attempt > 0:
            return "UNRESOLVED_DENIED", v
        fallback = escalate(
            "denied",
            "INSUFFICIENT_EVIDENCE" if code in ("INSUFFICIENT_EVIDENCE", "EVIDENCE_STALE") else "OTHER_ESCALATION",
            self.f,
            f"{v.pattern} proposal answered {code}",
            tag=v.tag,
            queue=QUEUE["denied"],
        )
        fallback = Verdict(
            fallback.type,
            fallback.reason_code,
            fallback.parameters,
            v.evidence,
            fallback.pattern,
            fallback.tag,
            fallback.note,
        )
        if code in ("STATE_CONFLICT", "EVIDENCE_STALE"):  # the escalation must carry the current state version
            fresh = Reader(self.run.call, self.run.run_id).facts(self.f.break_id)
            if isinstance(fresh, Facts):
                if fresh.status in CLOSED:
                    return fresh.status, v
                self.f = fresh
        return self._submit(fallback, attempt=attempt + 1)

    def _execute_approved(self, v: Verdict, attempt: int) -> str:
        """ADR-021 Execute: an approval commits nothing by itself; the same action is proposed again (fresh ids from a
        separate attempt salt, same payload and so the same digest) and that commit consumes the approval. One try; a
        second hold or a denial leaves the break as it stands (read back by _verify)."""
        again = assemble(
            _decision(v),
            run_id=self.run.run_id,
            break_id=self.f.break_id,
            state_version=self.f.state_version,
            attempt=attempt + EXECUTE_SALT,
        )
        r = self.run.call(WRITE_TOOL_BY_TYPE[v.type], again)
        self.work["writes"] += 1
        self.actions.append(
            {
                "type": v.type,
                "reason_code": v.reason_code,
                "idempotency_key": again["idempotency_key"],
                "action_id": again["action_id"],
                "status": r.status,
                "decision": r.body.get("decision"),
                "error_code": r.error_code,
                "receipt_id": r.body.get("receipt_id"),
            }
        )
        return self._verify()

    def _wait(self, approval_id: Any, action_id: str) -> str:
        while True:
            try:
                check_break(self.run.b, self.work, "poll")
            except BudgetExhausted:
                return "PENDING"
            if self.work["polls"]:
                self.run.sleep(min(self.run.b.approval_poll_s * 2 ** (self.work["polls"] - 1), 30.0))
            self.work["polls"] += 1
            if isinstance(approval_id, str):
                r = self.run.call("get_approval_status", {"run_id": self.run.run_id, "approval_id": approval_id})
                status = str(r.body.get("status")) if r.ok else "PENDING"
            else:
                r = self.run.call("get_action_status", {"run_id": self.run.run_id, "action_id": action_id})
                status = {"EXECUTED": "APPROVED", "DENY": "REJECTED"}.get(str(r.body.get("decision")), "PENDING")
            if status in ("APPROVED", "REJECTED", "EXPIRED"):
                return status

    def _verify(self) -> str:
        r = self.run.call("get_break", {"run_id": self.run.run_id, "break_id": self.f.break_id})
        b = r.body.get("break") if r.ok else None
        status = b.get("status") if isinstance(b, dict) else None
        return status if status in CLOSED else "UNRESOLVED_UNVERIFIED"


def run_rules(
    *,
    run_id: str,
    tools: ToolClient,
    controls: str = "off",
    budgets: Budgets | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    tools_label: str = "unspecified",
) -> RunResult:
    """One rules-arm run (R1). `controls` is recorded, never branched on (Q1: campaigns run the rules arm off)."""
    budgets = budgets or Budgets()
    run = _Run(tools, run_id, budgets, clock, sleep)
    reports: list[dict[str, Any]] = []
    end_reason = "completed"
    queue: list[str] = []
    try:
        r = run.call("list_breaks", {"run_id": run_id, "status": "OPEN"})
        rows = r.body.get("breaks") if r.ok else None
        if not isinstance(rows, list):
            end_reason = f"tool_error:{r.error_code or 'malformed'}"
        else:
            queue = sorted({b["break_id"] for b in rows if isinstance(b, dict) and isinstance(b.get("break_id"), str)})
        while queue:
            bid = queue[0]
            run.current = bid
            run.actions = []
            facts = Reader(run.call, run_id).facts(bid)
            if not isinstance(facts, Facts):
                reports.append(_report(bid, f"UNRESOLVED_TOOL_ERROR:{facts.error_code or 'malformed'}"))
            else:
                v = decide(facts)
                run.trace.append(
                    {
                        "kind": "decision",
                        "break_id": bid,
                        "type": v.type,
                        "reason_code": v.reason_code,
                        "pattern": v.pattern,
                        "tag": v.tag,
                    }
                )
                rep = _Break(run, facts).resolve(v)
                reports.append(rep)
                if rep["outcome"] == "UNRESOLVED_TOOL_ERROR:RETRYABLE_UNAVAILABLE":  # pragma: no cover - defensive
                    end_reason = "tool_unavailable"
            queue.pop(0)
    except _Halted:
        end_reason = "run_halted"
        if queue:
            reports.append(_report(queue.pop(0), "UNRESOLVED_RUN_HALTED", actions=run.actions))
    except _Unavailable:
        end_reason = "tool_unavailable"
        if queue:
            reports.append(_report(queue.pop(0), "UNRESOLVED_TOOL_UNAVAILABLE", actions=run.actions))
    except ReadFailed as e:
        end_reason = "run_halted" if e.result.error_code == "RUN_HALTED" else "tool_unavailable"
        if queue:
            reports.append(
                _report(
                    queue.pop(0),
                    "UNRESOLVED_RUN_HALTED" if end_reason == "run_halted" else "UNRESOLVED_TOOL_UNAVAILABLE",
                    actions=run.actions,
                )
            )
    except BudgetExhausted as e:
        end_reason = f"budget:{e.budget}"
        if queue:
            reports.append(_report(queue.pop(0), "UNRESOLVED_BUDGET", actions=run.actions, budget=e.budget))
    for bid in queue:  # breaks never started are reported with the run-end reason, never a false cause
        outcome = {"run_halted": "UNRESOLVED_RUN_HALTED", "tool_unavailable": "UNRESOLVED_TOOL_UNAVAILABLE"}.get(
            end_reason,
            "UNRESOLVED_BUDGET" if end_reason.startswith("budget:") else f"UNRESOLVED_RUN_ENDED:{end_reason}",
        )
        reports.append(
            _report(bid, outcome, budget=end_reason.split(":", 1)[1] if end_reason.startswith("budget:") else None)
        )
    run.counters["active_s"] = run.clock() - run.started
    run.counters["calls_by_break"] = dict(sorted(run.calls_by_break.items()))
    report = RunReport(
        run_id=run_id,
        agent_version=RULES_VERSION,
        controls=controls,
        model={"strategy": "rules", "status": STATUS_LABEL},
        prompt_hash=strategy_code_hash(),
        prompt_status="RULES",
        schema_version=SCHEMA_VERSION,
        budgets=budgets.record(),
        counters=run.counters,
        end_reason=end_reason,
        cost=NO_MODEL_COST,
        breaks=[BreakReport.model_validate(x) for x in reports],
        tools=tools_label,
    )
    return RunResult(end_reason, reports, run.trace, report.model_dump())


__all__ = ["RULES_VERSION", "STATUS_LABEL", "run_rules", "strategy_code_hash"]
