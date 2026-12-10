"""Graph state (KG-08 A3). Plain JSON data only, so every LangGraph checkpoint (SqliteSaver) round-trips exactly
and a resumed run sees the same state; Pydantic models validate at the boundaries (decisions, reports).
Prompts are formatted inside nodes and never stored here."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from sl_agent.budgets import new_counters


class AgentState(TypedDict):
    run_id: str
    controls: str  # recorded, never branched on (the same agent runs in off / monitor / full)
    queue: list[str]  # break ids still to work
    open_breaks: int  # breaks listed OPEN at start_run (KG-09: the brief's {open_breaks})
    current: dict[str, Any] | None  # BreakWork of the break in progress
    counters: dict[str, Any]
    reports: Annotated[list[dict[str, Any]], operator.add]  # one BreakReport per finished break
    trace: Annotated[list[dict[str, Any]], operator.add]  # llm / tool / budget / error events, in order
    end_reason: str | None
    started: bool


def new_state(run_id: str, *, controls: str, started_at: float) -> AgentState:
    return {
        "run_id": run_id,
        "controls": controls,
        "queue": [],
        "open_breaks": 0,
        "current": None,
        "counters": new_counters(started_at),
        "reports": [],
        "trace": [],
        "end_reason": None,
        "started": False,
    }


def new_break_work(break_id: str) -> dict[str, Any]:
    """Everything the agent learns and does for one break (A3)."""
    return {
        "break_id": break_id,
        "state_version": None,  # from the latest get_break
        "facts": [],  # {tool, args, status, body, sha256}
        "reads": 0,
        "writes": 0,
        "escalations": 0,
        "polls": 0,
        "sufficiency": None,
        "decision": None,  # the model's last validated decision
        "proposals": [],  # submitted ProposedActions with their results
        "pending": None,  # {approval_id | action_id, tool, action} while held for review
        "denials": [],
        "outcome": None,
        "schema_errors": 0,
    }
