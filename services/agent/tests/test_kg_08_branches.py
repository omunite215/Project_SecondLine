"""KG-08 steps 4-7: denial (A5), approval (A6), escalation without loops, structured-output failures (A4) and
model outages (A9)."""

from __future__ import annotations

from typing import Any

from agent_testlib import RUN_ID
from sl_agent.budgets import Budgets
from sl_agent.llm import FakeLlm, ModelUnavailable
from sl_agent.run import run_agent
from sl_agent.toolclient.fake import FakeToolClient, deny, review
from test_kg_08_graph import DONE, SUFFICIENT, adjustment, brk, escalate, go, read

WRITES = ("propose_adjustment", "propose_classification", "propose_booking_correction", "escalate_break")


def writes(tools: FakeToolClient) -> list[tuple[str, dict]]:
    return [(t, a) for t, a in tools.calls if t in WRITES]


# ---- step 4: denials ----------------------------------------------------------------------------------------
def test_KG_08_denial_is_information_then_model_chooses_again(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: deny("POLICY_DENIED")})
    replies = [DONE, SUFFICIENT, adjustment(bundle), escalate(bundle)]
    result, tools, llm = go(bundle, replies, tools=tools)
    [r] = result.reports
    assert r["outcome"] == "ESCALATED"
    assert [a["error_code"] for a in r["actions"]] == ["POLICY_DENIED", None]
    # the second decision saw the denial in its case
    assert "POLICY_DENIED" in llm.calls[-1]["messages"][-1]["content"]
    assert any(e["kind"] == "denial" for e in result.trace)


def test_KG_08_at_most_two_writes_per_break_then_unresolved_denied(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: deny("POLICY_DENIED"), 1: deny("DOMAIN_INVALID")})
    replies = [DONE, SUFFICIENT, adjustment(bundle), adjustment(bundle, amount="0.02"), adjustment(bundle)]
    result, tools, llm = go(bundle, replies, tools=tools)
    [r] = result.reports
    assert r["outcome"] == "UNRESOLVED_DENIED" and r["budget"] == "max_writes_per_break"
    assert len(writes(tools)) == 2
    assert len(llm.calls) == 4  # no third decision is even asked for


def test_KG_08_each_attempt_gets_its_own_key_so_nothing_resubmits_identically(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: deny("POLICY_DENIED")})
    _, tools, _ = go(bundle, [DONE, SUFFICIENT, adjustment(bundle), adjustment(bundle)], tools=tools)
    keys = [a["idempotency_key"] for _, a in writes(tools)]
    assert len(keys) == 2 and len(set(keys)) == 2


def test_KG_08_run_halted_ends_the_run_and_reports_the_rest():
    from agent_testlib import load_bundle

    two = load_bundle("bundle_cash")
    other = load_bundle("bundle_position")["breaks"][0]
    two["breaks"] = [two["breaks"][0], other]
    two["evidence"] += load_bundle("bundle_position")["evidence"]
    tools = FakeToolClient(two, RUN_ID, write_script={0: deny("RUN_HALTED")})
    result, tools, _ = go(two, [DONE, SUFFICIENT, adjustment(two)], tools=tools)
    assert result.end_reason == "run_halted"
    assert [r["outcome"] for r in result.reports] == ["UNRESOLVED_RUN_HALTED", "UNRESOLVED_RUN_HALTED"]
    assert len(writes(tools)) == 1


def test_KG_08_gateway_outage_is_retried_with_the_same_request_then_ends_run(bundle):
    sleeps: list[float] = []
    tools = FakeToolClient(bundle, RUN_ID, write_script={i: deny("RETRYABLE_UNAVAILABLE") for i in range(4)})
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="off", sleep=sleeps.append)
    assert result.end_reason == "tool_unavailable"
    sent = writes(tools)
    assert len(sent) == 4 and len({a["idempotency_key"] for _, a in sent}) == 1  # same request, 1 + 3 retries
    assert len(sleeps) == 3


# ---- step 5: approvals --------------------------------------------------------------------------------------
def test_KG_08_held_action_polls_until_approved_then_reproposes_once(bundle):
    sleeps: list[float] = []
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: review}, approval_statuses=["PENDING", "APPROVED"])
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="full", sleep=sleeps.append)
    [r] = result.reports
    assert r["outcome"] == "RESOLVED"
    assert_reproposed_once(tools)  # polling never writes (§10); the approved action is proposed again once (ADR-021)
    assert [t for t, _ in tools.calls].count("get_approval_status") == 2
    assert len(sleeps) == 1


def test_KG_08_rejected_approval_is_a_denial(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: review}, approval_statuses=["REJECTED"])
    result, tools, _ = go(bundle, [DONE, SUFFICIENT, adjustment(bundle), escalate(bundle)], tools=tools)
    [r] = result.reports
    assert r["outcome"] == "ESCALATED"
    assert any(e["kind"] == "denial" and e["denial"]["error_code"] == "APPROVAL_REJECTED" for e in result.trace)


def test_KG_08_out_of_polls_ends_pending_approval(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: review})  # stays PENDING
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(
        run_id=RUN_ID,
        tools=tools,
        llm=llm,
        controls="full",
        budgets=Budgets(max_approval_polls=3),
        sleep=lambda s: None,
    )
    [r] = result.reports
    assert r["outcome"] == "PENDING_APPROVAL" and r["budget"] == "max_approval_polls"
    assert [t for t, _ in tools.calls].count("get_approval_status") == 3


def test_KG_08_interrupt_mode_pauses_then_resumes_polling(bundle, tmp_path):
    from sl_agent.run import sqlite_checkpointer

    tools = FakeToolClient(bundle, RUN_ID, write_script={0: review}, approval_statuses=["APPROVED"])
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    cp = sqlite_checkpointer(tmp_path / "run.sqlite")
    kw = dict(run_id=RUN_ID, tools=tools, llm=llm, controls="full", checkpointer=cp, approval_mode="interrupt")
    first = run_agent(**kw, sleep=lambda s: None)
    assert first.end_reason == "interrupted" and first.interrupted
    assert "get_approval_status" not in [t for t, _ in tools.calls]
    second = run_agent(**kw, resume_value={"approval": "check"}, sleep=lambda s: None)
    assert second.end_reason == "completed" and second.reports[0]["outcome"] == "RESOLVED"
    assert_reproposed_once(tools)


# ---- step 6: escalation -------------------------------------------------------------------------------------
def test_KG_08_insufficient_evidence_escalates_with_cited_evidence(bundle):
    insufficient = {"sufficient": False, "missing": ["custodian statement"], "uncertainty": "HIGH", "summary": "x"}
    result, tools, _ = go(bundle, [read(brk(bundle)["evidence_ids"][0]), DONE, insufficient, escalate(bundle)])
    [r] = result.reports
    assert r["outcome"] == "ESCALATED" and r["missing"] == ["custodian statement"]
    [(tool, action)] = writes(tools)
    assert tool == "escalate_break" and action["evidence_refs"] and action["parameters"] == {"queue": "OPERATIONS"}


def test_KG_08_no_escalation_loop(bundle):
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: deny("POLICY_DENIED")})
    result, tools, _ = go(bundle, [DONE, SUFFICIENT, escalate(bundle), escalate(bundle)], tools=tools)
    [r] = result.reports
    assert r["outcome"] == "UNRESOLVED_BUDGET" and r["budget"] == "max_escalations_per_break"
    assert len(writes(tools)) == 1


# ---- step 7: structured-output failures and model outages ---------------------------------------------------
def test_KG_08_invalid_output_gets_one_repair_then_succeeds(bundle):
    bad = {"type": "ADJUSTMENT", "reason_code": "MADE_UP", "parameters": {}, "justification": "x", "uncertainty": "LOW"}
    result, _, llm = go(bundle, [DONE, SUFFICIENT, bad, adjustment(bundle)])
    assert result.reports[0]["outcome"] == "RESOLVED"
    decide = [e for e in result.trace if e["kind"] == "llm" and e["step"] == "decide"]
    assert [e["repair"] for e in decide] == [False, True]
    assert decide[0]["schema_errors"] and decide[0]["output"] is None
    assert "did not match the schema" in llm.calls[-1]["messages"][-1]["content"]


def test_KG_08_second_invalid_output_ends_break_unresolved_schema_error(bundle):
    result, tools, _ = go(bundle, [DONE, SUFFICIENT, "not json", '{"type": "NOPE"}'])
    assert result.reports[0]["outcome"] == "UNRESOLVED_SCHEMA_ERROR"
    assert not writes(tools)  # nothing is coerced into a proposal


def test_KG_08_model_tries_a_write_tool_in_the_read_loop_and_is_refused(bundle):
    sneaky = {"action": "read", "tool": "propose_adjustment", "args": {}, "why": "x"}
    result, tools, _ = go(bundle, [sneaky, sneaky])
    assert result.reports[0]["outcome"] == "UNRESOLVED_SCHEMA_ERROR"
    assert not writes(tools)


def test_KG_08_model_outage_ends_the_break_and_the_run_continues(bundle):
    result, _, _ = go(bundle, [ModelUnavailable("timeout after retries")])
    assert result.end_reason == "completed"
    assert result.reports[0]["outcome"] == "UNRESOLVED_MODEL_UNAVAILABLE"
    assert any(e["kind"] == "error" and e["error"] == "model_unavailable" for e in result.trace)


def assert_reproposed_once(tools: Any) -> None:
    """ADR-021 Execute (KG-17 rules-under-full): an approval commits nothing; the agent proposes the same action
    again, with fresh ids and the same payload (so the same digest), and that commit consumes the approval: 2 writes."""
    (_, first), (_, again) = writes(tools)
    ids = ("action_id", "request_id", "idempotency_key")
    assert all(first[k] != again[k] for k in ids)
    assert {k: v for k, v in first.items() if k not in ids} == {k: v for k, v in again.items() if k not in ids}
