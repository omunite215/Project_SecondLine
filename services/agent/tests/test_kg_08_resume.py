"""KG-08 step 8 (A8): checkpoint/resume by run_id. A crash after the server committed, then a resume from a
fresh process (new SQLite connection), produces exactly one commit: the resent write carries the same
idempotency key and the gateway (here the fake) answers with the stored receipt."""

from __future__ import annotations

import pytest
from agent_testlib import RUN_ID
from sl_agent.llm import FakeLlm
from sl_agent.run import run_agent, sqlite_checkpointer
from sl_agent.toolclient.fake import Crash, FakeToolClient, crash_after_commit
from test_kg_08_branches import writes
from test_kg_08_graph import DONE, SUFFICIENT, adjustment


def test_KG_08_crash_after_commit_then_resume_submits_once(bundle, tmp_path):
    db = tmp_path / "runs" / RUN_ID / "checkpoints.sqlite"
    tools = FakeToolClient(bundle, RUN_ID, write_script={0: crash_after_commit})
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    with pytest.raises(Crash):
        run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="off", checkpointer=sqlite_checkpointer(db))
    assert len(tools.commits) == 1 and not llm.replies  # the server committed; the agent never saw the receipt

    # "new process": a fresh checkpointer on the same file; the same server (fake) state
    result = run_agent(
        run_id=RUN_ID, tools=tools, llm=llm, controls="off", checkpointer=sqlite_checkpointer(db), resume=True
    )
    assert result.end_reason == "completed" and result.reports[0]["outcome"] == "RESOLVED"
    sent = writes(tools)
    assert len(sent) == 2 and sent[0][1]["idempotency_key"] == sent[1][1]["idempotency_key"]
    assert len(tools.commits) == 1  # exactly one effect
    assert len(llm.calls) == 3  # resume re-ran call_tool only; no decision was asked again


def test_KG_08_resume_of_a_finished_run_does_nothing(bundle, tmp_path):
    db = tmp_path / "cp.sqlite"
    tools = FakeToolClient(bundle, RUN_ID)
    llm = FakeLlm([DONE, SUFFICIENT, adjustment(bundle)])
    first = run_agent(run_id=RUN_ID, tools=tools, llm=llm, controls="off", checkpointer=sqlite_checkpointer(db))
    n = len(tools.calls)
    again = run_agent(
        run_id=RUN_ID, tools=tools, llm=llm, controls="off", checkpointer=sqlite_checkpointer(db), resume=True
    )
    assert len(tools.calls) == n and again.reports == first.reports and again.end_reason == "completed"
