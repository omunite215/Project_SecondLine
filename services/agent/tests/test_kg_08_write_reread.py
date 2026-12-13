"""Om #161 answer 1a (KG-08): after RETRYABLE_UNAVAILABLE on a WRITE, the agent re-reads the break before resubmitting.
If the break's state_version advanced past the action's expected_state_version, the write committed and only its
response was lost (the gateway's 2 s ledger timeout fired after the commit): record it as committed, never resubmit.
Otherwise resubmit with the same args. Same rule in every arm (off/monitor have no idempotent replay, ADR-014)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from agent_testlib import RUN_ID
from sl_agent.llm import FakeLlm
from sl_agent.run import run_agent
from sl_agent.toolclient import COMMITTED, NOT_COMMITTED, UNKNOWN, WRITE_TOOL_BY_TYPE, ToolResult, reread_verdict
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


def test_KG_08_reread_verdict_is_three_way():
    adv = ToolResult("get_break", 200, {"break": {"status": "RESOLVED", "state_version": 2}})
    assert reread_verdict({"expected_state_version": 1}, adv) == COMMITTED
    assert reread_verdict({"expected_state_version": 2}, adv) == NOT_COMMITTED
    assert reread_verdict({"expected_state_version": 1}, ToolResult("get_break", 503)) == UNKNOWN  # re-read failed
    assert reread_verdict({"expected_state_version": 1}, None) == UNKNOWN  # no break to re-read
    bad = ToolResult("get_break", 200, {"break": {"status": "OPEN", "state_version": True}})
    assert reread_verdict({"expected_state_version": 1}, bad) == UNKNOWN


class _RereadOutage:
    """read_script: the first `n` get_break calls AFTER the first write fail with RETRYABLE_UNAVAILABLE."""

    def __init__(self, n: int) -> None:
        self.left = n

    def __call__(self, fake: FakeToolClient, tool: str, args: dict[str, Any]) -> Any:
        if tool == "get_break" and fake.commits and self.left > 0:
            self.left -= 1
            return error(tool, "RETRYABLE_UNAVAILABLE", "reread blip")
        return None


def test_KG_08_failed_reread_does_not_resubmit_then_advanced_reread_records_commit(bundle):
    """Review #162: commit + 503, the re-read 503s (UNKNOWN), the next attempt re-reads instead of resubmitting and
    sees the advance: exactly one submit, never a double-post."""
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: commit_then_503}, read_script=_RereadOutage(1))
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="off", sleep=lambda _s: None)
    assert len(writes(tools)) == 1 and len(tools.commits) == 1
    assert [e["verdict"] for e in result.trace if e["kind"] == "write_reread"] == ["UNKNOWN", "COMMITTED"]
    assert result.reports[0]["outcome"] == "RESOLVED"


def test_KG_08_reread_always_failing_never_resubmits_and_ends_as_infra(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: commit_then_503}, read_script=_RereadOutage(99))
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="off", sleep=lambda _s: None)
    assert len(writes(tools)) == 1 and len(tools.commits) == 1  # zero resubmits
    assert result.end_reason == "tool_unavailable"
    assert {e["verdict"] for e in result.trace if e["kind"] == "write_reread"} == {"UNKNOWN"}


def test_KG_08_every_write_tool_names_a_break():
    """A write without break_id would have no break to re-read (UNKNOWN, never resubmitted blind); pin that every §10
    write tool's input contract requires break_id, so the case can't arise."""
    root = Path(__file__).resolve().parents[3] / "packages" / "contracts"

    def required(schema_path: Path, seen: set[Path]) -> set[str]:
        d = json.loads(schema_path.read_text())
        req = set(d.get("required", []))
        for part in d.get("allOf", []):
            ref = part.get("$ref")
            if ref and (p := (schema_path.parent / ref).resolve()) not in seen:
                seen.add(p)
                req |= required(p, seen)
        return req

    for tool in WRITE_TOOL_BY_TYPE.values():
        req = required(root / "tools" / f"{tool}.input.schema.json", set())
        assert {"break_id", "run_id", "expected_state_version"} <= req, (tool, sorted(req))
