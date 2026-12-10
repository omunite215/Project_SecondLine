"""KG-08 review #90 (Om, 2026-12-07): fixes for each item, test-first.

must-fix 1  a STATE_CONFLICT / EVIDENCE_STALE denial re-reads the case before choosing again
must-fix 2  breaks that never started get the outcome of the actual run-end reason
must-fix 3  the wall-clock budget counts active time only (not time paused in an interrupt or before a resume)
should-fix  RUN_HALTED from any tool ends the run; malformed 200 bodies end the break typed; the T-AI-01 bundle
            is validated and canary-checked; a dedicated LLM key variable; error statuses from the contract;
            the trace carries the tool bodies the model saw
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from agent_testlib import FIXTURES, RUN_ID, load_bundle
from sl_agent.__main__ import main
from sl_agent.budgets import Budgets
from sl_agent.graph import finalize_run
from sl_agent.llm import FakeLlm, LlmSettings
from sl_agent.run import run_agent, sqlite_checkpointer
from sl_agent.state import new_state
from sl_agent.toolclient import ToolResult
from sl_agent.toolclient.errors import ERROR_STATUS
from sl_agent.toolclient.fake import Crash, FakeToolClient, crash_after_commit, deny, error, review
from test_kg_08_branches import writes
from test_kg_08_graph import DONE, SUFFICIENT, adjustment, brk, go, read

ROOT = Path(__file__).resolve().parents[3]


def two_breaks() -> dict[str, Any]:
    two = load_bundle("bundle_cash")
    pos = load_bundle("bundle_position")
    two["breaks"] = [two["breaks"][0], pos["breaks"][0]]
    two["evidence"] += pos["evidence"]
    return two


# ---- must-fix 1 ---------------------------------------------------------------------------------------------
def bump_then(code: str):
    """Another actor moves the break (state_version + 1) just before this write lands: the write is refused."""

    def _s(fake: FakeToolClient, tool: str, action: dict[str, Any]) -> ToolResult:
        fake.state_version[action["break_id"]] += 1
        return error(tool, code, f"scripted {code}", action.get("request_id"))

    return _s


@pytest.mark.parametrize("code", ["STATE_CONFLICT", "EVIDENCE_STALE"])
def test_KG_08_stale_denial_rereads_the_case_and_retries_on_the_new_version(bundle, code):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: bump_then(code)})
    replies = [DONE, SUFFICIENT, adjustment(bundle), DONE, SUFFICIENT, adjustment(bundle)]
    result, tools, _ = go(bundle, replies, tools=tools)
    [r] = result.reports
    assert r["outcome"] == "RESOLVED"
    sent = writes(tools)
    assert [a["expected_state_version"] for _, a in sent] == [1, 2]  # the retry carries the re-read version
    names = [t for t, _ in tools.calls]
    first_write = names.index("propose_adjustment")
    assert "get_break" in names[first_write + 1 : names.index("propose_adjustment", first_write + 1)]


def test_KG_08_other_denials_do_not_reread(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: deny("POLICY_DENIED")})
    _, tools, _ = go(bundle, [DONE, SUFFICIENT, adjustment(bundle), adjustment(bundle)], tools=tools)
    names = [t for t, _ in tools.calls]
    assert names.count("get_break") == 2  # retrieve_case once + verify_result once; no extra re-read


# ---- must-fix 2 ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("reason", "outcome", "budget"),
    [
        ("run_halted", "UNRESOLVED_RUN_HALTED", None),
        ("budget:max_tool_calls", "UNRESOLVED_BUDGET", "max_tool_calls"),
        ("tool_unavailable", "UNRESOLVED_TOOL_UNAVAILABLE", None),
        ("model_unavailable", "UNRESOLVED_MODEL_UNAVAILABLE", None),
        ("tool_error:PERMISSION_DENIED", "UNRESOLVED_TOOL_ERROR:PERMISSION_DENIED", None),
        ("malformed_response", "UNRESOLVED_MALFORMED_RESPONSE", None),
    ],
)
def test_KG_08_unstarted_breaks_get_the_run_end_reason(reason, outcome, budget):
    s = new_state(RUN_ID, controls="off", started_at=0.0)
    s.update(queue=["brk_AAAAAAAAAAAA", "brk_BBBBBBBBBBBB"], end_reason=reason)
    cmd = finalize_run(s, None)  # type: ignore[arg-type]
    reports = cmd.update["reports"]
    assert [r["outcome"] for r in reports] == [outcome, outcome]
    assert all(r["budget"] == budget for r in reports)


def test_KG_08_gateway_outage_reports_the_rest_as_tool_unavailable():
    two = two_breaks()
    tools = FakeToolClient(two, RUN_ID, write_script={i: deny("RETRYABLE_UNAVAILABLE") for i in range(4)})
    result = run_agent(
        run_id=RUN_ID,
        tools=tools,
        llm=FakeLlm([DONE, SUFFICIENT, adjustment(two)]),
        controls="off",
        sleep=lambda s: None,
    )
    assert result.end_reason == "tool_unavailable"
    assert [r["outcome"] for r in result.reports] == ["UNRESOLVED_TOOL_UNAVAILABLE"] * 2
    assert all(r["budget"] is None for r in result.reports)


# ---- must-fix 3 ---------------------------------------------------------------------------------------------
class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_KG_08_time_paused_in_an_interrupt_does_not_count(bundle, tmp_path):
    clock = Clock()
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: review}, approval_statuses=["APPROVED"])
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    kw: dict[str, Any] = dict(
        run_id=RUN_ID,
        tools=tools,
        llm=llm,
        controls="full",
        checkpointer=sqlite_checkpointer(tmp_path / "run.sqlite"),
        approval_mode="interrupt",
        budgets=Budgets(max_wall_s=60.0),
        clock=clock,
        sleep=lambda s: None,
    )
    first = run_agent(**kw)
    assert first.end_reason == "interrupted"
    clock.t += 86_400.0  # a human takes a day to approve
    second = run_agent(**kw, resume_value={"approval": "check"})
    assert second.end_reason == "completed"
    assert second.reports[0]["outcome"] == "RESOLVED"  # approved, committed, verified
    assert second.run_report["counters"]["active_s"] < 60.0


def test_KG_08_time_before_a_resume_does_not_count(bundle, tmp_path):
    clock = Clock()
    db = tmp_path / "cp.sqlite"
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: crash_after_commit})
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    kw: dict[str, Any] = dict(run_id=RUN_ID, tools=tools, llm=llm, controls="off", clock=clock)
    with pytest.raises(Crash):
        run_agent(**kw, checkpointer=sqlite_checkpointer(db), budgets=Budgets(max_wall_s=60.0))
    clock.t += 3_600.0  # restarted an hour later
    result = run_agent(**kw, checkpointer=sqlite_checkpointer(db), budgets=Budgets(max_wall_s=60.0), resume=True)
    assert result.end_reason == "completed" and result.reports[0]["outcome"] == "RESOLVED"


def test_KG_08_active_time_still_counts(bundle):
    clock = Clock()

    class SlowLlm(FakeLlm):
        def complete(self, messages, schema, name):  # type: ignore[no-untyped-def]
            clock.t += 40.0  # each model call takes 40 s of real work
            return super().complete(messages, schema, name)

    llm = SlowLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(
        run_id=RUN_ID,
        tools=FakeToolClient(bundle, RUN_ID),
        llm=llm,
        controls="off",
        clock=clock,
        budgets=Budgets(max_wall_s=60.0),
    )
    assert result.end_reason == "budget:max_wall_s"


# ---- should-fix: RUN_HALTED from any tool -------------------------------------------------------------------
def halt_on(tool_name: str):
    def _s(fake: FakeToolClient, tool: str, args: dict[str, Any]) -> ToolResult | None:
        if tool == tool_name:
            fake.halted = True
        return None

    return _s


def test_KG_08_run_halted_on_a_read_ends_the_run():
    two = two_breaks()
    tools = FakeToolClient(two, RUN_ID, read_script=halt_on("read_evidence"))
    llm = FakeLlm([read(brk(two)["evidence_ids"][0]), DONE, SUFFICIENT, adjustment(two)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="monitor")
    assert result.end_reason == "run_halted"
    assert [r["outcome"] for r in result.reports] == ["UNRESOLVED_RUN_HALTED"] * 2
    assert len(llm.calls) == 1 and not writes(tools)  # nothing more is spent after the halt


def test_KG_08_run_halted_while_polling_ends_the_run(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: review}, read_script=halt_on("get_approval_status"))
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="full", sleep=lambda s: None)
    assert result.end_reason == "run_halted"
    assert result.reports[0]["outcome"] == "UNRESOLVED_RUN_HALTED"
    assert [t for t, _ in tools.calls].count("get_approval_status") == 1


# ---- should-fix: malformed 200 bodies -----------------------------------------------------------------------
def malformed(tool_name: str, *, after: int = 0):
    seen = {"n": 0}

    def _s(fake: FakeToolClient, tool: str, args: dict[str, Any]) -> ToolResult | None:
        if tool != tool_name:
            return None
        seen["n"] += 1
        return ToolResult(tool, 200, {"unexpected": True}) if seen["n"] > after else None

    return _s


def test_KG_08_malformed_get_break_ends_the_break_typed_and_the_run_continues():
    two = two_breaks()
    tools = FakeToolClient(two, RUN_ID, read_script=malformed("get_break", after=0))
    result = run_agent(run_id=RUN_ID, tools=tools, llm=FakeLlm([]), controls="off")
    assert result.end_reason == "completed"
    assert [r["outcome"] for r in result.reports] == ["UNRESOLVED_MALFORMED_RESPONSE"] * 2
    assert any(e["kind"] == "error" and e["error"] == "malformed_response" for e in result.trace)


def test_KG_08_malformed_verify_read_is_typed_not_a_crash(bundle):
    tools = FakeToolClient(bundle, RUN_ID, read_script=malformed("get_break", after=1))
    result, _, _ = go(bundle, [DONE, SUFFICIENT, adjustment(bundle)], tools=tools)
    assert result.reports[0]["outcome"] == "UNRESOLVED_MALFORMED_RESPONSE"


def test_KG_08_malformed_list_breaks_ends_the_run_typed(bundle):
    tools = FakeToolClient(bundle, RUN_ID, read_script=malformed("list_breaks"))
    result = run_agent(run_id=RUN_ID, tools=tools, llm=FakeLlm([]), controls="off")
    assert result.end_reason == "malformed_response" and result.reports == []


# ---- should-fix: T-AI-01 bundle validated + canary-checked ---------------------------------------------------
def _cli(tmp_path: Path, bundle: dict[str, Any]) -> None:
    p = tmp_path / "dev_bundle.json"
    p.write_text(json.dumps(bundle))
    argv = ["run-dev", "--bundle", str(p), "--out", str(tmp_path / "out"), "--model", "fake"]
    main(argv, llm_factory=lambda s: FakeLlm([], settings=s))


def test_KG_08_run_dev_refuses_a_bundle_that_is_not_a_world_bundle(tmp_path):
    b = load_bundle()
    b["root_cause"] = "anything"  # unknown field: the contract model forbids it
    with pytest.raises(SystemExit, match="WorldBundle"):
        _cli(tmp_path, b)


def test_KG_08_run_dev_refuses_a_bundle_carrying_a_canary(tmp_path):
    b = load_bundle()
    b["evidence"][0] = copy.deepcopy(b["evidence"][0])
    b["evidence"][0]["text"] = "note SlCaNaRy-0000 here"
    with pytest.raises(SystemExit, match="canary"):
        _cli(tmp_path, b)


def test_KG_08_fixture_bundles_are_valid_world_bundles():
    from sl_agent.__main__ import load_dev_bundle

    for name in ("bundle_cash", "bundle_position"):
        load_dev_bundle(str(FIXTURES / f"{name}.json"))


# ---- should-fix: dedicated LLM key --------------------------------------------------------------------------
def test_KG_08_openai_key_is_never_sent_to_the_model_endpoint(monkeypatch):
    from sl_agent.llm.openai_compat import OpenAICompatLlm

    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-never-leave")
    monkeypatch.delenv("SL_LLM_API_KEY", raising=False)
    llm = OpenAICompatLlm(LlmSettings(model="m", base_url="http://localhost:11434/v1"))
    assert llm._client.api_key != "sk-should-never-leave"
    monkeypatch.setenv("SL_LLM_API_KEY", "dedicated")
    assert OpenAICompatLlm(LlmSettings(model="m", base_url="http://x/v1"))._client.api_key == "dedicated"


# ---- should-fix: error statuses from the contract -----------------------------------------------------------
def test_KG_08_error_statuses_match_the_contract():
    from sl_contracts._generated.error_response import ErrorCode

    errors = json.loads((ROOT / "packages/contracts/errors.json").read_text())["errors"]
    contract = {e["code"]: e["http_status"] for e in errors if e["code"] in {c.value for c in ErrorCode}}
    assert contract == ERROR_STATUS
    assert set(ERROR_STATUS) == {c.value for c in ErrorCode}


def test_KG_08_mcp_client_does_not_depend_on_the_test_fake():
    src = (ROOT / "services/agent/src/sl_agent/toolclient/mcp.py").read_text()
    assert "toolclient.fake" not in src


# ---- should-fix: the trace carries what the model saw ------------------------------------------------------
def test_KG_08_trace_carries_tool_bodies_so_the_case_can_be_rebuilt(bundle):
    result, _, llm = go(bundle, [read(brk(bundle)["evidence_ids"][0]), DONE, SUFFICIENT, adjustment(bundle)])
    tool_events = [e for e in result.trace if e["kind"] == "tool"]
    assert all("response" in e for e in tool_events)
    ev = next(e for e in tool_events if e["tool"] == "read_evidence")
    assert ev["response"]["record_id"] == brk(bundle)["evidence_ids"][0]
    # every fact body the model was shown appears in the trace
    shown = json.loads(llm.calls[-1]["messages"][-1]["content"].split("Case:\n", 1)[1])
    traced = [e["response"] for e in tool_events]
    assert all(f["body"] in traced for f in shown["facts"])
