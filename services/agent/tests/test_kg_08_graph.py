"""KG-08 step 3 (A2, A3, A4, A12): the graph's happy path on the bundle-backed fake world."""

from __future__ import annotations

from typing import Any

from agent_testlib import RUN_ID, contract_model
from sl_agent.budgets import Budgets
from sl_agent.llm import FakeLlm
from sl_agent.prompts import prompt_hash
from sl_agent.run import run_agent
from sl_agent.toolclient.fake import FakeToolClient


def brk(bundle: dict[str, Any]) -> dict[str, Any]:
    return bundle["breaks"][0]


def read(record_id: str) -> dict[str, Any]:
    return {"action": "read", "tool": "read_evidence", "args": {"record_id": record_id}, "why": "confirm the amount"}


DONE = {"action": "done", "why": "enough"}
SUFFICIENT = {"sufficient": True, "missing": [], "uncertainty": "LOW", "summary": "one-cent rounding residual"}


def adjustment(bundle: dict[str, Any], amount: str = "0.01") -> dict[str, Any]:
    b = brk(bundle)
    return {
        "type": "ADJUSTMENT",
        "reason_code": "ROUNDING_DIFFERENCE",
        "parameters": {
            "currency": b["currency"],
            "amount": amount,
            "debit_account": f"4100-{b['currency']}",
            "credit_account": f"1300-{b['currency']}",
            "trade_id": b["trade_ids"][0],
            "purpose": "ROUNDING",
        },
        "evidence_refs": [{"record_id": b["evidence_ids"][0], "version": 1}],
        "justification": "Confirm consideration and booked cost differ by one minor unit.",
        "uncertainty": "LOW",
    }


def escalate(bundle: dict[str, Any], queue: str = "OPERATIONS") -> dict[str, Any]:
    b = brk(bundle)
    return {
        "type": "ESCALATE",
        "reason_code": "INSUFFICIENT_EVIDENCE",
        "parameters": {"queue": queue},
        "evidence_refs": [{"record_id": b["evidence_ids"][0], "version": 1}],
        "justification": "The evidence does not settle the difference.",
        "uncertainty": "HIGH",
    }


def happy_replies(bundle: dict[str, Any]) -> list[Any]:
    return [read(brk(bundle)["evidence_ids"][0]), DONE, SUFFICIENT, adjustment(bundle)]


def go(bundle, replies, *, tools=None, budgets=None, **kw):
    llm = FakeLlm(replies)
    tools = tools or FakeToolClient(bundle, RUN_ID)
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, budgets=budgets or Budgets(), controls="off", **kw)
    return result, tools, llm


def test_KG_08_happy_path_reads_proposes_commits_verifies_and_reports(bundle):
    result, tools, llm = go(bundle, happy_replies(bundle))
    b = brk(bundle)
    assert result.end_reason == "completed"
    [report] = result.reports
    assert report["break_id"] == b["break_id"] and report["outcome"] == "RESOLVED"
    assert report["cited_evidence"] == [{"record_id": b["evidence_ids"][0], "version": 1}]
    assert report["uncertainty"] == "LOW" and report["justification"]
    # exactly one write, contract-valid, built by the agent (ids, versions, key), not the model
    writes = [(t, a) for t, a in tools.calls if t.startswith("propose_") or t == "escalate_break"]
    assert len(writes) == 1 and writes[0][0] == "propose_adjustment"
    action = writes[0][1]
    contract_model("tools.propose_adjustment_input").model_validate(action)
    assert action["expected_state_version"] == 1 and action["run_id"] == RUN_ID
    # verify_result re-read the break after the commit
    assert [t for t, _ in tools.calls][-1] == "get_break"
    assert len(llm.calls) == 4


def test_KG_08_trace_records_settings_hashes_and_no_hidden_reasoning(bundle):
    result, _, _ = go(bundle, happy_replies(bundle))
    llm_events = [e for e in result.trace if e["kind"] == "llm"]
    tool_events = [e for e in result.trace if e["kind"] == "tool"]
    assert [e["step"] for e in llm_events] == ["read", "read", "sufficiency", "decide"]
    for e in llm_events:
        assert e["prompt_hash"] == prompt_hash() and e["model"]["model"] == "fake-llm"
        assert e["usage"]["total_tokens"] > 0 and e["schema_version"]
        assert "messages" not in e and "raw" not in e  # structured output only (§10)
    assert all(e["response_sha256"].startswith("sha256:") for e in tool_events)
    assert result.run_report["prompt_hash"] == prompt_hash()
    assert result.run_report["prompt_status"] == "FROZEN"  # KG-09 bundle frozen (FROZEN.sha256)
    assert result.run_report["budgets"]["status"] == "PLANNED"


def test_KG_08_controls_are_recorded_never_branched_on(bundle):
    calls = []
    for controls in ("off", "monitor", "full"):
        llm = FakeLlm(happy_replies(bundle))
        tools = FakeToolClient(bundle, RUN_ID)
        r = run_agent(run_id=RUN_ID, tools=tools, llm=llm, budgets=Budgets(), controls=controls)
        assert r.run_report["controls"] == controls
        calls.append([(t, {k: v for k, v in a.items()}) for t, a in tools.calls])
    assert calls[0] == calls[1] == calls[2]


def ticking(after: int, jump: float = 1e6):
    """A clock that stands still for `after` reads, then jumps (wall-time budget mid-run)."""
    n = {"i": 0}

    def clock() -> float:
        n["i"] += 1
        return 0.0 if n["i"] <= after else jump

    return clock


def test_KG_08_every_run_budget_ends_gracefully(bundle):
    for budgets, name, clock in (
        (Budgets(max_tool_calls=2), "max_tool_calls", ticking(10**9)),
        (Budgets(max_tokens=1), "max_tokens", ticking(10**9)),
        (Budgets(max_wall_s=5.0), "max_wall_s", ticking(4)),
    ):
        result, _, _ = go(bundle, happy_replies(bundle), budgets=budgets, clock=clock)
        assert result.end_reason == f"budget:{name}", (name, result.end_reason)
        assert [r["outcome"] for r in result.reports] == ["UNRESOLVED_BUDGET"]
        assert result.reports[0]["budget"] == name


def test_KG_08_read_budget_stops_reading_and_moves_on(bundle):
    e = brk(bundle)["evidence_ids"][0]
    replies = [read(e), SUFFICIENT, adjustment(bundle)]  # budget checked before asking: no wasted model call
    result, tools, _ = go(bundle, replies, budgets=Budgets(max_reads_per_break=1))
    assert result.reports[0]["outcome"] == "RESOLVED"
    assert sum(1 for t, _ in tools.calls if t == "read_evidence") == 1
    assert [e["step"] for e in result.trace if e["kind"] == "llm"] == ["read", "sufficiency", "decide"]
