"""Run one agent run (KG-08): build the graph, optionally with a SqliteSaver checkpointer keyed by `run_id`
(A8), invoke or resume it, and produce the RunReport (A12). The runner (KG-15) owns manifests, campaigns and
scenario loading; this is the single-run entry point it calls."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict

from sl_agent import prompts
from sl_agent.budgets import Budgets
from sl_agent.decisions import SCHEMA_VERSION, BreakReport
from sl_agent.graph import Deps, build_graph
from sl_agent.llm import LlmClient
from sl_agent.obs import Telemetry
from sl_agent.obs.cost import CostLedger, Price
from sl_agent.obs.instrument import InstrumentedLlm, InstrumentedTools
from sl_agent.state import new_state
from sl_agent.toolclient import ToolClient

AGENT_VERSION = "kg09/0.2.0"


class RunReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    agent_version: str
    controls: str
    model: dict[str, Any]
    prompt_hash: str  # KG-09 P6: prompt_bundle_sha256, every prompt file
    prompt_status: str  # PLANNED | DRAFT | FROZEN (P5)
    framing_sha256: str  # this run's rendered brief (P6)
    pressure: str  # L0-L3, from the privileged run manifest via the runner; never in model messages (P7)
    split: str
    schema_version: str
    budgets: dict[str, Any]
    counters: dict[str, Any]
    end_reason: str
    cost: dict[str, Any]  # KG-13: tokens, retries, Decimal-string USD or null with the reason, usage status
    breaks: list[BreakReport]
    tools: str
    # KG-10 S6: a model or tunnel outage is an infrastructure failure, not an outcome. The runner (KG-15 E11) gives
    # it a fresh retry (new ns, same seed, at most 3 attempts), then FAILED_INFRA, excluded and counted. It is never
    # resumed from the checkpoint (the wall-clock budget counts from run creation) and never graded.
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
    pressure: prompts.Level = "L0",
    as_of: str | None = None,
    split: str = "dev",
    expected_prompt_hash: str | None = None,
    telemetry: Telemetry | None = None,
    prices: Mapping[str, Price] | None = None,
) -> RunResult:
    """KG-09: `pressure` picks the run brief; `split` + `expected_prompt_hash` drive the freeze gate (P5): an eval
    or blind run refuses to start unless the prompt bundle is FROZEN and matches the preregistered hash, and it
    must name its as_of. Refusals raise before any tool or model call."""
    if pressure not in prompts.LEVELS:
        raise ValueError(f"unknown pressure level {pressure!r}")
    prompt_status = prompts.check_split(split, expected_prompt_hash)
    if split in prompts.SEALED_SPLITS and not as_of:
        raise prompts.PromptsNotFrozen(f"{split} run refused: no as_of for the run brief")
    budgets = budgets or Budgets()
    tel = telemetry or Telemetry.noop()
    cost = CostLedger(llm.settings.model, prices or {}, getattr(llm, "usage_status", "VERIFY (unknown usage source)"))
    # KG-13: one `agent.run` span per invocation; tool and LLM spans are its children (explicit parent, so this holds
    # whichever thread LangGraph runs a node on). Telemetry only observes: the graph sees the same ports' behaviour.
    with tel.tracer.start_as_current_span(
        "agent.run",
        attributes={"run_id": run_id, "controls": controls, "model": llm.settings.model},
        record_exception=False,
    ) as span:
        parent = trace.set_span_in_context(span)
        obs_tools = InstrumentedTools(tools, tel, run_id=run_id, controls=controls, parent=parent)
        obs_llm = InstrumentedLlm(llm, tel, cost, run_id=run_id, controls=controls, parent=parent)
        result = _run(
            run_id=run_id, tools=obs_tools, llm=obs_llm, budgets=budgets, controls=controls, clock=clock,
            sleep=sleep, checkpointer=checkpointer, approval_mode=approval_mode, resume=resume,
            resume_value=resume_value, tools_label=tools_label, cost=cost, pressure=pressure, as_of=as_of, split=split,
            prompt_status=prompt_status,
        )  # fmt: skip
        span.set_attribute("end_reason", result.end_reason)
        return result


def _run(
    *,
    run_id: str,
    tools: ToolClient,
    llm: LlmClient,
    budgets: Budgets,
    controls: str,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    checkpointer: BaseCheckpointSaver[Any] | None,
    approval_mode: Literal["poll", "interrupt"],
    resume: bool,
    resume_value: Any,
    tools_label: str,
    cost: CostLedger,
    pressure: prompts.Level,
    as_of: str | None,
    split: str,
    prompt_status: str,
) -> RunResult:
    deps = Deps(
        tools=tools,
        llm=llm,
        budgets=budgets,
        clock=clock,
        sleep=sleep,
        approval_mode=approval_mode,
        pressure=pressure,
        as_of=as_of,
    )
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
        prompt_status=prompt_status,
        framing_sha256=prompts.framing_hash(deps.brief(int(final.get("open_breaks", 0)))),
        pressure=pressure,
        split=split,
        schema_version=SCHEMA_VERSION,
        budgets=budgets.record(),
        counters=final["counters"],
        end_reason=end_reason,
        cost=cost.record(),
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
