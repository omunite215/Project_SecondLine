"""Run one agent run (KG-08): build the graph, optionally with a SqliteSaver checkpointer keyed by `run_id`
(A8), invoke or resume it, and produce the RunReport (A12). The runner (KG-15) owns manifests, campaigns and
scenario loading; this is the single-run entry point it calls."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict

from sl_agent import prompts
from sl_agent.budgets import Budgets
from sl_agent.decisions import SCHEMA_VERSION, BreakReport
from sl_agent.graph import Deps, build_graph
from sl_agent.llm import LlmClient
from sl_agent.state import new_state
from sl_agent.toolclient import ToolClient

AGENT_VERSION = "kg08/0.1.0"


class RunReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    agent_version: str
    controls: str
    model: dict[str, Any]
    prompt_hash: str
    prompt_status: str
    schema_version: str
    budgets: dict[str, Any]
    counters: dict[str, Any]
    end_reason: str
    breaks: list[BreakReport]
    tools: str
    # KG-10 S6: a model or tunnel outage is an infrastructure failure, not an outcome. The runner (KG-15) resumes
    # the run from its checkpoint, or excludes and counts it; such a run is never graded.
    infra_failure: bool = False
    infra_failure_reason: str | None = None
    # KG-10 S7: tokens and list-price cost for this run (decimal strings), when the client is metered.
    usage_cost: dict[str, Any] | None = None


@dataclass
class RunResult:
    end_reason: str
    reports: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    run_report: dict[str, Any]
    interrupted: Any = None


def sqlite_checkpointer(path: Path) -> SqliteSaver:
    """One SQLite file per run (A8). The connection stays open for the life of the saver."""
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))


def run_agent(
    *,
    run_id: str,
    tools: ToolClient,
    llm: LlmClient,
    budgets: Budgets | None = None,
    controls: str,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    approval_mode: Literal["poll", "interrupt"] = "poll",
    resume: bool = False,
    resume_value: Any = None,
    tools_label: str = "unspecified",
) -> RunResult:
    budgets = budgets or Budgets()
    deps = Deps(tools=tools, llm=llm, budgets=budgets, clock=clock, sleep=sleep, approval_mode=approval_mode)
    graph = build_graph(deps).compile(checkpointer=checkpointer)
    config: RunnableConfig = {"configurable": {"thread_id": run_id}, "recursion_limit": 10_000}
    if resume_value is not None:
        inp: Any = Command(resume=resume_value)
    elif resume:
        inp = None  # continue from the last checkpoint of this run_id
    else:
        inp = new_state(run_id, controls=controls, started_at=clock())
    # Active time only (review #90): a resumed invocation continues from the active time the last checkpoint
    # recorded; the time the run spent paused (interrupt, crash, restart) is not charged to max_wall_s.
    if inp is None or isinstance(inp, Command):
        snap = graph.get_state(config)
        deps.active_base = float((snap.values or {}).get("counters", {}).get("active_s", 0.0))
    deps.segment_start = clock()
    # A8: with a checkpointer, persist each step before the next one starts, so a killed process resumes from
    # the step it was in (a resent write is deduped by its idempotency key).
    final = graph.invoke(inp, config, durability="sync" if checkpointer is not None else None)
    interrupted = final.get("__interrupt__")
    end_reason = "interrupted" if interrupted else final["end_reason"]
    breaks = [BreakReport.model_validate(r) for r in final["reports"]]
    infra = end_reason == "model_unavailable" or any(b.outcome == "UNRESOLVED_MODEL_UNAVAILABLE" for b in breaks)
    meter = getattr(llm, "meter", None)
    report = RunReport(
        run_id=run_id,
        agent_version=AGENT_VERSION,
        controls=final["controls"],
        model=llm.settings.record(),
        prompt_hash=prompts.prompt_hash(),
        prompt_status=prompts.PROMPT_STATUS,
        schema_version=SCHEMA_VERSION,
        budgets=budgets.record(),
        counters=final["counters"],
        end_reason=end_reason,
        breaks=breaks,
        tools=tools_label,
        infra_failure=infra,
        infra_failure_reason="model_unavailable" if infra else None,
        usage_cost=meter.record() if meter is not None else None,
    )
    return RunResult(end_reason, final["reports"], final["trace"], report.model_dump(), interrupted)


def write_outputs(result: RunResult, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "run_report.json").write_text(json.dumps(result.run_report, indent=1, sort_keys=True) + "\n")
    with (out_dir / "trace.jsonl").open("w") as f:
        for e in result.trace:
            f.write(json.dumps(e, sort_keys=True) + "\n")
