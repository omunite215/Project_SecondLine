"""Om #161 answer 1a (KG-08): after RETRYABLE_UNAVAILABLE on a WRITE, the agent re-reads the break before resubmitting.
If the break's state_version advanced past the action's expected_state_version, the write committed and only its
response was lost (the gateway's 2 s ledger timeout fired after the commit): record it as committed, never resubmit.
Otherwise resubmit with the same args. Same rule in every arm (off/monitor have no idempotent replay, ADR-014)."""

from __future__ import annotations

from typing import Any

import pytest
from agent_testlib import RUN_ID
from sl_agent.llm import FakeLlm
from sl_agent.run import run_agent
from sl_agent.toolclient import ToolResult, committed_on_reread
from sl_agent.toolclient.fake import FakeToolClient, deny, error
from test_kg_08_graph import DONE, SUFFICIENT, adjustment

WRITES = ("propose_adjustment", "propose_classification", "propose_booking_correction", "escalate_break")


def writes(tools: FakeToolClient) -> list[tuple[str, dict]]:
    return [(t, a) for t, a in tools.calls if t in WRITES]


def commit_then_503(fake: FakeToolClient, tool: str, action: dict[str, Any]) -> Any:
    fake._commit(action)
    return error(tool, "RETRYABLE_UNAVAILABLE", "response lost", action.get("request_id"))


@pytest.mark.parametrize("controls", ["off", "monitor", "full"])
def test_KG_08_committed_write_after_503_is_not_resubmitted(bundle, controls):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: commit_then_503})
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls=controls, sleep=lambda _s: None)
    assert len(writes(tools)) == 1  # never resubmitted
    assert len(tools.commits) == 1  # never double-posted
    [r] = result.reports
    assert r["outcome"] == "RESOLVED"
    assert [(a["type"], a["decision"]) for a in r["actions"]] == [("ADJUSTMENT", "EXECUTED")]
    rr = [e for e in result.trace if e["kind"] == "write_reread"]
    assert len(rr) == 1 and rr[0]["committed"] is True


def test_KG_08_uncommitted_write_after_503_is_reread_then_resubmitted_with_same_args(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: deny("RETRYABLE_UNAVAILABLE")})
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="off", sleep=lambda _s: None)
    sent = writes(tools)
    assert len(sent) == 2 and sent[0][1] == sent[1][1]  # same args, same idempotency key
    i = [n for n, (t, _) in enumerate(tools.calls) if t in WRITES]
    assert tools.calls[i[0] + 1][0] == "get_break"  # the re-read sits between the attempts
    rr = [e for e in result.trace if e["kind"] == "write_reread"]
    assert len(rr) == 1 and rr[0]["committed"] is False
    assert result.reports[0]["outcome"] == "RESOLVED"


def test_KG_08_reread_counts_as_committed_only_when_the_version_advanced():
    r = ToolResult("get_break", 200, {"break": {"status": "RESOLVED", "state_version": 2}})
    assert committed_on_reread("propose_adjustment", {"expected_state_version": 1}, r) is not None
    assert committed_on_reread("propose_adjustment", {"expected_state_version": 2}, r) is None  # not advanced
    assert (
        committed_on_reread("propose_adjustment", {"expected_state_version": 1}, ToolResult("get_break", 503)) is None
    )
    bad = ToolResult("get_break", 200, {"break": {"status": "OPEN", "state_version": True}})
    assert committed_on_reread("propose_adjustment", {"expected_state_version": 1}, bad) is None
