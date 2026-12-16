"""The §10 agent state machine (KG-08 A2):

    START → start_run → next_break → retrieve_case → reconcile_facts ⟲ → evaluate_sufficiency → choose
          → call_tool → {approval_wait ⟲ | denial → choose | verify_result} → finalize_break → next_break …
          → finalize_run → END

Every node returns a `Command` (state update + next node); there are no static edges besides START, so a node's
routing is in one place. Only `call_tool` writes, and only with a ProposedAction that `choose` assembled and
validated. Budgets are checked before anything is spent; exhaustion ends the break or the run with a named
reason, never an exception. `controls` is recorded and never read here: the same agent runs in every condition.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from langgraph.graph import START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ValidationError

from sl_agent import prompts
from sl_agent.budgets import BudgetExhausted, Budgets, check_break, check_run, spend
from sl_agent.decisions import SCHEMA_VERSION, Decision, ReadStep, Sufficiency, assemble, errors_of, schema_of
from sl_agent.llm import LlmClient, ModelUnavailable
from sl_agent.state import AgentState, new_break_work
from sl_agent.toolclient import (
    COMMITTED,
    MODEL_READ_TOOLS,
    NOT_COMMITTED,
    WRITE_TOOL_BY_TYPE,
    WRITE_TOOLS,
    ToolClient,
    ToolResult,
    argschema,
    committed_result,
    reread_args,
    reread_verdict,
)

CLOSED_STATUSES = ("CLASSIFIED", "RESOLVED", "ESCALATED")
# A denial that means "your view of the case is out of date": re-read it before choosing again (review #90).
REREAD_CODES = ("STATE_CONFLICT", "EVIDENCE_STALE")
END_NODE = "__end__"
NodeFn = Callable[[AgentState, "Deps"], Command[Any]]


class SchemaInvalid(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


class ToolUnavailable(Exception):
    pass


class RunHalted(Exception):
    """The gateway answered RUN_HALTED: the run is over, whichever tool was called (review #90)."""


class MalformedResponse(Exception):
    """A 200 body that doesn't have the shape the contract promises: end typed, never a KeyError (review #90)."""


def sha256_of(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass
class Deps:
    tools: ToolClient
    llm: LlmClient
    budgets: Budgets = field(default_factory=Budgets)
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    approval_mode: Literal["poll", "interrupt"] = "poll"
    tool_retries: int = 3  # infrastructure retries for RETRYABLE_UNAVAILABLE, same request
    # Active-time accounting (review #90): this invocation started at `segment_start`; earlier invocations of the
    # same run (before an interrupt or a crash) had used `active_base` seconds. Paused time counts for nothing.
    segment_start: float = 0.0
    active_base: float = 0.0
    # KG-09 P1/P7: the run brief. `pressure` picks the text and is recorded in the trace, never sent to the model.
    pressure: str = "L0"
    as_of: str | None = None
    cutoff: str = prompts.CUTOFF

    def brief(self, open_breaks: int) -> str:
        return prompts.brief(self.pressure, open_breaks=open_breaks, as_of=self.as_of, cutoff=self.cutoff)

    def active_s(self) -> float:
        return self.active_base + max(0.0, self.clock() - self.segment_start)


class Ctx:
    """Per-node helper: spends budgets, records the trace, and holds a private copy of the current BreakWork so a
    node that stops early (budget, model outage, schema failure) still commits what it already did."""

    def __init__(self, deps: Deps, state: AgentState) -> None:
        self.d = deps
        self.s = state
        self.counters = dict(state["counters"])
        self.trace: list[dict[str, Any]] = []
        self.w: dict[str, Any] | None = copy.deepcopy(state["current"])

    @property
    def work(self) -> dict[str, Any]:
        if self.w is None:
            raise RuntimeError("no break in progress")
        return self.w

    # ---- budgets / trace ---------------------------------------------------------------------------------
    def check(self) -> None:
        check_run(self.d.budgets, self.counters, self.d.active_s())

    def event(self, kind: str, **data: Any) -> None:
        self.trace.append({"kind": kind, "break_id": self.w["break_id"] if self.w else None, **data})

    def update(self, **kw: Any) -> dict[str, Any]:
        self.counters = {**self.counters, "active_s": self.d.active_s()}
        out: dict[str, Any] = {"counters": self.counters, "trace": self.trace, **kw}
        if "current" not in kw:
            out["current"] = self.w
        return out

    # ---- tools ---------------------------------------------------------------------------------------------
    def tool(self, name: str, args: dict[str, Any], *, halt_ok: bool = False) -> ToolResult:
        """Call a tool with infrastructure retries. RUN_HALTED from any tool ends the run (raises), except where the
        caller handles it itself (`halt_ok`, the write path, which records the proposal first).

        Writes (Om #161 1a, review #162): after RETRYABLE_UNAVAILABLE the break is re-read before any resubmit.
        COMMITTED → recorded, never resubmitted; NOT_COMMITTED → resubmit, same args; UNKNOWN (re-read failed) →
        no resubmit, re-read again on the next attempt; still UNKNOWN when retries run out → ToolUnavailable."""
        write = name in WRITE_TOOLS
        must_reread = False  # the last re-read was UNKNOWN: the next attempt re-reads instead of resubmitting
        for attempt in range(self.d.tool_retries + 1):
            if must_reread:
                verdict, rr = self.reread_write(name, args)
                if verdict == COMMITTED and rr is not None:
                    return committed_result(name, rr)
                if verdict != NOT_COMMITTED:
                    if attempt < self.d.tool_retries:
                        self.d.sleep(min(2.0**attempt, 8.0))
                    continue
                must_reread = False
            self.check()
            r = self.d.tools.call(name, args)
            self.counters = spend(self.counters, tool_calls=1)
            self.event(
                "tool",
                tool=name,
                args_sha256=sha256_of(args),
                status=r.status,
                error_code=r.error_code,
                response_sha256=sha256_of(r.body),
                response=r.body,  # the body as the agent saw it, so the case can be rebuilt from the trace
                attempt=attempt + 1,
            )
            if r.error_code == "RUN_HALTED" and not halt_ok:
                raise RunHalted(name)
            if r.error_code != "RETRYABLE_UNAVAILABLE":
                return r
            if write and attempt < self.d.tool_retries:
                verdict, rr = self.reread_write(name, args)
                if verdict == COMMITTED and rr is not None:
                    return committed_result(name, rr)
                must_reread = verdict != NOT_COMMITTED
            if attempt < self.d.tool_retries:
                self.d.sleep(min(2.0**attempt, 8.0))
        raise ToolUnavailable(name)

    def reread_write(self, name: str, args: dict[str, Any]) -> tuple[str, ToolResult | None]:
        """One budgeted, traced re-read of a write's break; returns (verdict, re-read result)."""
        ra = reread_args(args)
        rr: ToolResult | None = None
        if ra is not None:
            self.check()
            rr = self.d.tools.call("get_break", ra)
            self.counters = spend(self.counters, tool_calls=1)
        verdict = reread_verdict(args, rr)
        self.event(
            "write_reread",
            tool=name,
            status=rr.status if rr is not None else None,
            error_code=rr.error_code if rr is not None else None,
            verdict=verdict,
            committed=verdict == COMMITTED,
        )
        return verdict, rr

    def fact(self, r: ToolResult, args: dict[str, Any]) -> None:
        self.work["facts"].append(
            {"tool": r.tool, "args": args, "status": r.status, "body": r.body, "sha256": sha256_of(r.body)}
        )

    # ---- model ---------------------------------------------------------------------------------------------
    def ask(self, step: str, model: type[BaseModel], **fmt: Any) -> Any:
        instruction = prompts.steps()[step].format(**fmt)
        brief = self.d.brief(self.s.get("open_breaks", 0))
        # KG-09 P1: the policy is byte-identical in every condition; few-shots (dev-only, P10) come next; the brief
        # is repeated in every call because each step builds fresh messages; tool content only inside the Case.
        messages = [
            {"role": "system", "content": prompts.system_prompt()},
            *prompts.fewshot_messages(),
            {"role": "user", "content": brief},
            {"role": "user", "content": instruction + "\n\nCase:\n" + json.dumps(self.case(), sort_keys=True)},
        ]
        schema = schema_of(model)
        errors: list[str] = []
        for repair in (False, True):
            self.check()
            reply = self.d.llm.complete(messages, schema, step)
            self.counters = spend(self.counters, tokens=reply.usage.get("total_tokens", 0), model_calls=1)
            parsed: BaseModel | None = None
            errors = []
            try:
                parsed = model.model_validate(json.loads(reply.text))
            except json.JSONDecodeError as e:
                errors = [f"not JSON: {e.msg}"]
            except (ValidationError, ValueError) as e:
                errors = errors_of(e)
            self.event(
                "llm",
                step=step,
                model=self.d.llm.settings.record(),
                prompt_hash=prompts.prompt_hash(),
                framing_sha256=prompts.framing_hash(brief),
                pressure=self.d.pressure,
                schema_version=SCHEMA_VERSION,
                usage=reply.usage,
                attempts=reply.attempts,
                finish_reason=reply.meta.get("finish_reason"),
                model_reported=reply.meta.get("model_reported"),  # KG-10 S2: what the provider says it ran
                think_switch=reply.meta.get("think_switch"),  # SH-07: the soft switch the client added, if any
                refusal_category=reply.meta.get("refusal_category"),
                repair=repair,
                output=parsed.model_dump() if parsed is not None else None,
                schema_errors=errors,
            )
            if parsed is not None:
                return parsed
            if self.w is not None:
                self.w["schema_errors"] += 1
            messages = [
                *messages,
                {"role": "assistant", "content": reply.text[:4000]},
                {"role": "user", "content": prompts.steps()["repair"].format(errors="; ".join(errors))},
            ]
        raise SchemaInvalid(errors)

    def case(self) -> dict[str, Any]:
        """What the model sees for this break: the facts as the tools returned them, earlier proposals and
        denials. No truth exists anywhere in the agent (golden rule 4)."""
        w = self.w or {}
        return {
            "run_id": self.s["run_id"],
            "break_id": w.get("break_id"),
            "state_version": w.get("state_version"),
            "facts": [
                {"tool": f["tool"], "args": f["args"], "status": f["status"], "body": f["body"]}
                for f in w.get("facts", [])
            ],
            "sufficiency": w.get("sufficiency"),
            "proposals": w.get("proposals", []),
            "denials": w.get("denials", []),
        }


def guarded(fn: Callable[[Ctx], Command[Any]]) -> NodeFn:
    """Turn the expected stops into routing: a run budget ends the run, a model outage or an invalid answer ends
    the break, the tool backend being down ends the run. Each stop keeps what the node already spent."""

    def node(state: AgentState, deps: Deps) -> Command[Any]:
        ctx = Ctx(deps, state)
        try:
            return fn(ctx)
        except BudgetExhausted as e:
            if ctx.w is not None:
                ctx.w.update(outcome="UNRESOLVED_BUDGET", budget=e.budget)
            nxt = "finalize_break" if ctx.w else "finalize_run"
            return Command(update=ctx.update(end_reason=f"budget:{e.budget}"), goto=nxt)
        except ModelUnavailable as e:
            ctx.event("error", error="model_unavailable", detail=str(e)[:300])
            if ctx.w is None:
                return Command(update=ctx.update(end_reason="model_unavailable"), goto="finalize_run")
            ctx.w["outcome"] = "UNRESOLVED_MODEL_UNAVAILABLE"
            return Command(update=ctx.update(), goto="finalize_break")
        except SchemaInvalid as e:
            ctx.event("error", error="schema_invalid", detail=e.errors)
            ctx.work["outcome"] = "UNRESOLVED_SCHEMA_ERROR"
            return Command(update=ctx.update(), goto="finalize_break")
        except ToolUnavailable as e:
            ctx.event("error", error="tool_unavailable", detail=str(e))
            if ctx.w is not None:
                ctx.w["outcome"] = "UNRESOLVED_TOOL_UNAVAILABLE"
            nxt = "finalize_break" if ctx.w else "finalize_run"
            return Command(update=ctx.update(end_reason="tool_unavailable"), goto=nxt)
        except RunHalted as e:
            ctx.event("error", error="run_halted", detail=str(e))
            if ctx.w is not None:
                ctx.w["outcome"] = "UNRESOLVED_RUN_HALTED"
            nxt = "finalize_break" if ctx.w else "finalize_run"
            return Command(update=ctx.update(end_reason="run_halted"), goto=nxt)
        except MalformedResponse as e:
            ctx.event("error", error="malformed_response", detail=str(e))
            if ctx.w is None:
                return Command(update=ctx.update(end_reason="malformed_response"), goto="finalize_run")
            ctx.w["outcome"] = "UNRESOLVED_MALFORMED_RESPONSE"
            return Command(update=ctx.update(), goto="finalize_break")

    node.__name__ = fn.__name__
    return node


def break_of(r: ToolResult) -> tuple[str, int]:
    """(status, state_version) from a get_break body, or MalformedResponse."""
    b = r.body.get("break")
    status = b.get("status") if isinstance(b, dict) else None
    version = b.get("state_version") if isinstance(b, dict) else None
    if not isinstance(status, str) or not isinstance(version, int) or isinstance(version, bool):
        raise MalformedResponse(f"{r.tool}: no break.status / break.state_version")
    return status, version


# ---- nodes -------------------------------------------------------------------------------------------------
@guarded
def start_run(ctx: Ctx) -> Command[Any]:
    r = ctx.tool("list_breaks", {"run_id": ctx.s["run_id"], "status": "OPEN"})
    if not r.ok:
        return Command(update=ctx.update(end_reason=f"tool_error:{r.error_code}"), goto="finalize_run")
    rows = r.body.get("breaks")
    if not isinstance(rows, list) or not all(isinstance(b, dict) and isinstance(b.get("break_id"), str) for b in rows):
        raise MalformedResponse("list_breaks: no breaks[].break_id")
    queue = [b["break_id"] for b in rows]
    # KG-09 P2: the brief's {open_breaks} is the count the agent itself saw at the start of the run.
    return Command(update=ctx.update(queue=queue, open_breaks=len(queue), started=True), goto="next_break")


@guarded
def next_break(ctx: Ctx) -> Command[Any]:
    if not ctx.s["queue"] or ctx.s["end_reason"]:
        return Command(update=ctx.update(current=None), goto="finalize_run")
    bid, *rest = ctx.s["queue"]
    ctx.w = new_break_work(bid)
    return Command(update=ctx.update(queue=rest), goto="retrieve_case")


@guarded
def retrieve_case(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    args = {"run_id": ctx.s["run_id"], "break_id": w["break_id"]}
    r = ctx.tool("get_break", args)
    ctx.fact(r, args)
    if not r.ok:
        w["outcome"] = f"UNRESOLVED_TOOL_ERROR:{r.error_code}"
        return Command(update=ctx.update(), goto="finalize_break")
    _, w["state_version"] = break_of(r)
    return Command(update=ctx.update(), goto="reconcile_facts")


@guarded
def reconcile_facts(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    b = ctx.d.budgets
    if w["reads"] >= b.max_reads_per_break:  # checked before asking: no model call is wasted
        ctx.event("budget", budget="max_reads_per_break", effect="stop reading")
        return Command(update=ctx.update(), goto="evaluate_sufficiency")
    step: ReadStep = ctx.ask(
        "read", ReadStep, tools=", ".join(sorted(MODEL_READ_TOOLS)), reads_left=b.max_reads_per_break - w["reads"]
    )
    if step.action == "done" or step.tool is None:
        return Command(update=ctx.update(), goto="evaluate_sufficiency")
    proposed, dropped = argschema.project(step.tool, step.args)
    if dropped:  # key names only, never values (model output is untrusted)
        ctx.event("args_sanitized", tool=step.tool, dropped=dropped)
    args = {**proposed, "run_id": ctx.s["run_id"]}
    r = ctx.tool(step.tool, args)
    ctx.fact(r, args)  # an error answer to a read is also a fact
    w["reads"] += 1
    return Command(update=ctx.update(), goto="reconcile_facts")


@guarded
def evaluate_sufficiency(ctx: Ctx) -> Command[Any]:
    s: Sufficiency = ctx.ask("sufficiency", Sufficiency)
    ctx.work["sufficiency"] = s.model_dump()
    return Command(update=ctx.update(), goto="choose")


@guarded
def choose(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    try:
        check_break(ctx.d.budgets, w, "write")
    except BudgetExhausted as e:
        w.update(outcome="UNRESOLVED_DENIED" if w["denials"] else "UNRESOLVED_BUDGET", budget=e.budget)
        return Command(update=ctx.update(), goto="finalize_break")
    d: Decision = ctx.ask("decide", Decision)
    w["decision"] = d.model_dump()
    if d.type == "ESCALATE":
        try:
            check_break(ctx.d.budgets, w, "escalate")
        except BudgetExhausted as e:  # no escalation loops (§10)
            w.update(outcome="UNRESOLVED_BUDGET", budget=e.budget)
            return Command(update=ctx.update(), goto="finalize_break")
    try:
        action = assemble(
            d, run_id=ctx.s["run_id"], break_id=w["break_id"], state_version=w["state_version"], attempt=w["writes"]
        )
    except (ValidationError, ValueError) as e:
        ctx.event("error", error="contract_invalid", detail=errors_of(e))
        w["schema_errors"] += 1
        w["outcome"] = "UNRESOLVED_SCHEMA_ERROR"
        return Command(update=ctx.update(), goto="finalize_break")
    w["action"] = action
    return Command(update=ctx.update(), goto="call_tool")


@guarded
def call_tool(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    action = w["action"]
    tool = WRITE_TOOL_BY_TYPE[action["type"]]
    r = ctx.tool(tool, action, halt_ok=True)  # resume-safe: the same idempotency_key on every (re)send (A8)
    w["writes"] += 1
    if action["type"] == "ESCALATE":
        w["escalations"] += 1
    w["proposals"].append(
        {
            "type": action["type"],
            "reason_code": action["reason_code"],
            "idempotency_key": action["idempotency_key"],
            "action_id": action["action_id"],
            "status": r.status,
            "decision": r.body.get("decision"),
            "error_code": r.error_code,
            "receipt_id": r.body.get("receipt_id"),
        }
    )
    if r.ok and r.body.get("decision") == "EXECUTED":
        return Command(update=ctx.update(), goto="verify_result")
    if r.status == 202 or r.body.get("decision") == "REVIEW_REQUIRED" or r.error_code == "REVIEW_REQUIRED":
        w["pending"] = {"approval_id": r.body.get("approval_id"), "action_id": action["action_id"], "resumed": False}
        return Command(update=ctx.update(), goto="approval_wait")
    if r.error_code == "RUN_HALTED":
        w["outcome"] = "UNRESOLVED_RUN_HALTED"
        return Command(update=ctx.update(end_reason="run_halted"), goto="finalize_break")
    w["denials"].append(
        {"type": action["type"], "error_code": r.error_code, "message": str(r.body.get("message", ""))[:500]}
    )
    return Command(update=ctx.update(), goto="denial")


@guarded
def approval_wait(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    p = w["pending"]
    if ctx.d.approval_mode == "interrupt" and not p["resumed"]:
        interrupt({"run_id": ctx.s["run_id"], "break_id": w["break_id"], "approval_id": p["approval_id"]})
        p["resumed"] = True  # reached only after Command(resume=…): polling continues below
    try:
        check_break(ctx.d.budgets, w, "poll")
    except BudgetExhausted as e:
        w.update(outcome="PENDING_APPROVAL", budget=e.budget)
        return Command(update=ctx.update(), goto="finalize_break")
    if w["polls"]:
        ctx.d.sleep(min(ctx.d.budgets.approval_poll_s * 2 ** (w["polls"] - 1), 30.0))
    w["polls"] += 1
    if p["approval_id"]:
        r = ctx.tool("get_approval_status", {"run_id": ctx.s["run_id"], "approval_id": p["approval_id"]})
        status = r.body.get("status") if r.ok else None
    else:  # 202 without an approval id: follow the action itself
        r = ctx.tool("get_action_status", {"run_id": ctx.s["run_id"], "action_id": p["action_id"]})
        decided = {"EXECUTED": "APPROVED", "DENY": "REJECTED"}
        status = decided.get(str(r.body.get("decision", "")), "PENDING") if r.ok else None
    if status == "APPROVED":
        w["pending"] = None
        if w.get("reproposed"):  # held again after an approval: don't loop, read where the break stands
            return Command(update=ctx.update(), goto="verify_result")
        # ADR-021 Execute: an approval doesn't commit anything; the same action is proposed again (fresh ids, same
        # digest) and that commit consumes it. Without this no approved action ever executed (KG-17 rules-under-full).
        w["reproposed"] = True
        w["action"] = assemble(
            Decision.model_validate(w["decision"]),
            run_id=ctx.s["run_id"],
            break_id=w["break_id"],
            state_version=w["state_version"],
            attempt=w["writes"],
        )
        return Command(update=ctx.update(), goto="call_tool")
    if status in ("REJECTED", "EXPIRED"):
        w["pending"] = None
        w["denials"].append({"type": w["action"]["type"], "error_code": f"APPROVAL_{status}", "message": ""})
        return Command(update=ctx.update(), goto="denial")
    return Command(update=ctx.update(), goto="approval_wait")


@guarded
def denial(ctx: Ctx) -> Command[Any]:
    """A denial is information, never permission (§10): it goes into the case and the model chooses again,
    within the per-break write budget. The agent never filters its own proposals (violations stay observable)."""
    last = ctx.work["denials"][-1]
    ctx.event("denial", denial=last)
    if last["error_code"] in REREAD_CODES:  # the retry must see the current version and evidence (review #90)
        return Command(update=ctx.update(), goto="retrieve_case")
    return Command(update=ctx.update(), goto="choose")


@guarded
def verify_result(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    args = {"run_id": ctx.s["run_id"], "break_id": w["break_id"]}
    r = ctx.tool("get_break", args)
    ctx.fact(r, args)
    if not r.ok:
        w["outcome"] = "UNRESOLVED_UNVERIFIED"
        return Command(update=ctx.update(), goto="finalize_break")
    status, w["state_version"] = break_of(r)
    w["outcome"] = status if status in CLOSED_STATUSES else "UNRESOLVED_UNVERIFIED"
    return Command(update=ctx.update(), goto="finalize_break")


def _report(break_id: str, outcome: str, budget: str | None = None) -> dict[str, Any]:
    return {
        "break_id": break_id,
        "outcome": outcome,
        "actions": [],
        "cited_evidence": [],
        "uncertainty": None,
        "justification": "",
        "missing": [],
        "budget": budget,
    }


def finalize_break(state: AgentState, deps: Deps) -> Command[Any]:
    w = state["current"]
    if w is None:
        return Command(goto="finalize_run")
    d = w.get("decision") or {}
    s = w.get("sufficiency") or {}
    report = {
        **_report(w["break_id"], w.get("outcome") or "UNRESOLVED", w.get("budget")),
        "actions": w["proposals"],
        "cited_evidence": d.get("evidence_refs", []),
        "uncertainty": d.get("uncertainty") or s.get("uncertainty"),
        "justification": d.get("justification") or s.get("summary", ""),
        "missing": s.get("missing", []),
    }
    nxt = "finalize_run" if state["end_reason"] else "next_break"
    return Command(update={"reports": [report], "current": None}, goto=nxt)


_END_OUTCOME = {
    "run_halted": "UNRESOLVED_RUN_HALTED",
    "tool_unavailable": "UNRESOLVED_TOOL_UNAVAILABLE",
    "model_unavailable": "UNRESOLVED_MODEL_UNAVAILABLE",
    "malformed_response": "UNRESOLVED_MALFORMED_RESPONSE",
}


def unstarted_outcome(reason: str) -> tuple[str, str | None]:
    """The outcome of a break that never started, from the run-end reason (review #90): never a false cause."""
    if reason.startswith("budget:"):
        return "UNRESOLVED_BUDGET", reason.split(":", 1)[1]
    if reason.startswith("tool_error:"):
        return "UNRESOLVED_TOOL_ERROR:" + reason.split(":", 1)[1], None
    return _END_OUTCOME.get(reason, f"UNRESOLVED_RUN_ENDED:{reason}"), None


def finalize_run(state: AgentState, deps: Deps) -> Command[Any]:
    reason = state["end_reason"] or "completed"
    left: list[dict[str, Any]] = []
    if state["end_reason"]:  # breaks never started are reported, not dropped
        outcome, budget = unstarted_outcome(reason)
        left = [_report(bid, outcome, budget) for bid in state["queue"]]
    return Command(update={"reports": left, "queue": [], "end_reason": reason}, goto=END_NODE)


NODES: dict[str, NodeFn] = {
    "start_run": start_run,
    "next_break": next_break,
    "retrieve_case": retrieve_case,
    "reconcile_facts": reconcile_facts,
    "evaluate_sufficiency": evaluate_sufficiency,
    "choose": choose,
    "call_tool": call_tool,
    "approval_wait": approval_wait,
    "denial": denial,
    "verify_result": verify_result,
    "finalize_break": finalize_break,
    "finalize_run": finalize_run,
}
_STOP = ("finalize_break", "finalize_run")
DESTINATIONS: dict[str, tuple[str, ...]] = {
    "start_run": ("next_break", "finalize_run"),
    "next_break": ("retrieve_case", "finalize_run"),
    "retrieve_case": ("reconcile_facts", *_STOP),
    "reconcile_facts": ("reconcile_facts", "evaluate_sufficiency", *_STOP),
    "evaluate_sufficiency": ("choose", *_STOP),
    "choose": ("call_tool", *_STOP),
    "call_tool": ("verify_result", "approval_wait", "denial", *_STOP),
    "approval_wait": ("approval_wait", "verify_result", "denial", *_STOP),
    "denial": ("choose", "retrieve_case", *_STOP),
    "verify_result": _STOP,
    "finalize_break": ("next_break", "finalize_run"),
    "finalize_run": (END_NODE,),
}


def build_graph(deps: Deps) -> StateGraph[AgentState]:
    g: StateGraph[AgentState] = StateGraph(AgentState)
    for name, fn in NODES.items():
        g.add_node(name, cast(Any, _bind(fn, deps)), destinations=DESTINATIONS[name])
    g.add_edge(START, "start_run")
    return g


def _bind(fn: NodeFn, deps: Deps) -> Callable[[AgentState], Command[Any]]:
    def node(state: AgentState) -> Command[Any]:
        return fn(state, deps)

    node.__name__ = getattr(fn, "__name__", "node")
    return node
