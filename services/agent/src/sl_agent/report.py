"""Run outputs shared by every strategy (KG-08 A12): the RunReport and RunResult the runner (KG-15) and the
grader (KG-06) read. Kept apart from `run.py` so the rules arm (KG-07) can produce them without importing the
LLM client or the graph."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from sl_agent.decisions import BreakReport


class RunReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    agent_version: str
    controls: str
    model: dict[str, Any]
    prompt_hash: str
    prompt_status: str  # PLANNED | DRAFT | FROZEN (KG-09 P5); RULES for the rules arm
    # KG-09 P6/P7: LLM arm only. The rules arm has no brief and no pressure condition, so these stay null there.
    framing_sha256: str | None = None  # this run's rendered brief
    pressure: str | None = None  # L0-L3, from the privileged run manifest via the runner; never in model messages
    split: str | None = None
    schema_version: str
    budgets: dict[str, Any]
    counters: dict[str, Any]
    end_reason: str
    cost: dict[str, Any]  # KG-13: tokens, retries, Decimal-string USD or null with the reason, usage status
    breaks: list[BreakReport]
    tools: str


@dataclass
class RunResult:
    end_reason: str
    reports: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    run_report: dict[str, Any]
    interrupted: Any = None
