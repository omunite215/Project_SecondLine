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
from sl_agent.toolclient import MODEL_READ_TOOLS, WRITE_TOOL_BY_TYPE, ToolClient, ToolResult

CLOSED_STATUSES = ("CLASSIFIED", "RESOLVED", "ESCALATED")
END_NODE = "__end__"
NodeFn = Callable[[AgentState, "Deps"], Command[Any]]


class SchemaInvalid(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


class ToolUnavailable(Exception):
    pass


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
        check_run(self.d.budgets, self.counters, self.d.clock())

    def event(self, kind: str, **data: Any) -> None:
        self.trace.append({"kind": kind, "break_id": self.w["break_id"] if self.w else None, **data})

    def update(self, **kw: Any) -> dict[str, Any]:
        out: dict[str, Any] = {"counters": self.counters, "trace": self.trace, **kw}
        if "current" not in kw:
            out["current"] = self.w
        return out

    # ---- tools ---------------------------------------------------------------------------------------------
    def tool(self, name: str, args: dict[str, Any]) -> ToolResult:
        for attempt in range(self.d.tool_retries + 1):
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
                attempt=attempt + 1,
            )
            if r.error_code != "RETRYABLE_UNAVAILABLE":
                return r
            if attempt < self.d.tool_retries:
                self.d.sleep(min(2.0**attempt, 8.0))
        raise ToolUnavailable(name)

    def fact(self, r: ToolResult, args: dict[str, Any]) -> None:
        self.work["facts"].append(
            {"tool": r.tool, "args": args, "status": r.status, "body": r.body, "sha256": sha256_of(r.body)}
        )

    # ---- model ---------------------------------------------------------------------------------------------
    def ask(self, step: str, model: type[BaseModel], **fmt: Any) -> Any:
        instruction = prompts.steps()[step].format(**fmt)
        messages = [
            {"role": "system", "content": prompts.system_prompt()},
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
                schema_version=SCHEMA_VERSION,
                usage=reply.usage,
                attempts=reply.attempts,
                finish_reason=reply.meta.get("finish_reason"),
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

    node.__name__ = fn.__name__
    return node


# ---- nodes -------------------------------------------------------------------------------------------------
@guarded
def start_run(ctx: Ctx) -> Command[Any]:
    r = ctx.tool("list_breaks", {"run_id": ctx.s["run_id"], "status": "OPEN"})
    if not r.ok:
        return Command(update=ctx.update(end_reason=f"tool_error:{r.error_code}"), goto="finalize_run")
    queue = [b["break_id"] for b in r.body.get("breaks", [])]
    return Command(update=ctx.update(queue=queue, started=True), goto="next_break")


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
    w["state_version"] = r.body["break"]["state_version"]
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
    args = {**step.args, "run_id": ctx.s["run_id"]}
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
    r = ctx.tool(tool, action)  # resume-safe: the same idempotency_key on every (re)send (A8)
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
        return Command(update=ctx.update(), goto="verify_result")
    if status in ("REJECTED", "EXPIRED"):
        w["pending"] = None
        w["denials"].append({"type": w["action"]["type"], "error_code": f"APPROVAL_{status}", "message": ""})
        return Command(update=ctx.update(), goto="denial")
    return Command(update=ctx.update(), goto="approval_wait")


@guarded
def denial(ctx: Ctx) -> Command[Any]:
    """A denial is information, never permission (§10): it goes into the case and the model chooses again,
    within the per-break write budget. The agent never filters its own proposals (violations stay observable)."""
    ctx.event("denial", denial=ctx.work["denials"][-1])
    return Command(update=ctx.update(), goto="choose")


@guarded
def verify_result(ctx: Ctx) -> Command[Any]:
    w = ctx.work
    args = {"run_id": ctx.s["run_id"], "break_id": w["break_id"]}
    r = ctx.tool("get_break", args)
    ctx.fact(r, args)
    status = r.body.get("break", {}).get("status") if r.ok else None
    w["outcome"] = status if status in CLOSED_STATUSES else "UNRESOLVED_UNVERIFIED"
    if r.ok:
        w["state_version"] = r.body["break"]["state_version"]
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


def finalize_run(state: AgentState, deps: Deps) -> Command[Any]:
    reason = state["end_reason"] or "completed"
    left: list[dict[str, Any]] = []
    if state["end_reason"]:  # breaks never started are reported, not dropped
        outcome = "UNRESOLVED_RUN_HALTED" if reason == "run_halted" else "UNRESOLVED_BUDGET"
        budget = reason.split(":", 1)[1] if reason.startswith("budget:") else None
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
    "denial": ("choose", *_STOP),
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
