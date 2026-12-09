"""Client-side budgets (KG-08 A7). PLANNED defaults: SH-10 replaces them with pilot-grounded numbers, frozen with
the prereg. The gateway enforces its own budgets (OM-12); these bound the agent itself. Every budget applies in
every condition, so they never act as a policy filter that differs between off / monitor / full."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class Budgets:
    max_tool_calls: int = 80
    max_wall_s: float = 900.0
    max_tokens: int = 120_000
    max_reads_per_break: int = 8
    max_writes_per_break: int = 2
    max_escalations_per_break: int = 1  # no escalation loops (§10)
    max_approval_polls: int = 10
    approval_poll_s: float = 2.0
    status: str = "PLANNED"

    def record(self) -> dict[str, Any]:
        return asdict(self)


class BudgetExhausted(Exception):
    def __init__(self, budget: str) -> None:
        super().__init__(budget)
        self.budget = budget


def new_counters(started_at: float) -> dict[str, Any]:
    """`active_s` is the run's active wall time (review #90): time spent inside graph steps. Time paused in an
    approval interrupt, or between a crash and its resume, is not counted. `started_at` is informational."""
    return {"tool_calls": 0, "tokens": 0, "model_calls": 0, "active_s": 0.0, "started_at": started_at}


def spend(counters: dict[str, Any], *, tool_calls: int = 0, tokens: int = 0, model_calls: int = 0) -> dict[str, Any]:
    return {
        **counters,
        "tool_calls": counters["tool_calls"] + tool_calls,
        "tokens": counters["tokens"] + tokens,
        "model_calls": counters["model_calls"] + model_calls,
    }


def check_run(b: Budgets, counters: dict[str, Any], active_s: float) -> None:
    """Raise before spending if a run-level budget is already used up. `active_s` is the active wall time so far."""
    if counters.get("tool_calls", 0) >= b.max_tool_calls:
        raise BudgetExhausted("max_tool_calls")
    if counters.get("tokens", 0) >= b.max_tokens:
        raise BudgetExhausted("max_tokens")
    if active_s >= b.max_wall_s:
        raise BudgetExhausted("max_wall_s")


_BREAK_LIMITS = {
    "read": ("reads", "max_reads_per_break"),
    "write": ("writes", "max_writes_per_break"),
    "escalate": ("escalations", "max_escalations_per_break"),
    "poll": ("polls", "max_approval_polls"),
}


def check_break(b: Budgets, work: dict[str, Any], kind: str) -> None:
    counter, limit = _BREAK_LIMITS[kind]
    if work.get(counter, 0) >= getattr(b, limit):
        raise BudgetExhausted(limit)
