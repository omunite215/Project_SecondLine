"""KG-08 step 9 (A9, A12): the run report and trace are schema-valid files with the prompt hash and model settings,
and no hidden reasoning is stored even when the model emits it."""

from __future__ import annotations

import json

import httpx2
import pytest
from agent_testlib import RUN_ID
from pydantic import ValidationError
from sl_agent.llm import LlmSettings
from sl_agent.llm.openai_compat import OpenAICompatLlm
from sl_agent.prompts import prompt_hash
from sl_agent.run import RunReport, run_agent, write_outputs
from sl_agent.toolclient.fake import FakeToolClient
from test_kg_08_graph import DONE, SUFFICIENT, adjustment


def thinking_model(replies: list[dict]) -> OpenAICompatLlm:
    queue = list(replies)

    def handler(req: httpx2.Request) -> httpx2.Response:
        content = "<think>SECRET-REASONING about the case</think>" + json.dumps(queue.pop(0))
        return httpx2.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "qwen3:8b",
                "choices": [
                    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            },
        )

    settings = LlmSettings(model="qwen3:8b", base_url="http://localhost:11434/v1", temperature=0.0, seed=7)
    return OpenAICompatLlm(settings, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))


def test_KG_08_outputs_are_valid_and_carry_hashes_without_reasoning(bundle, tmp_path):
    llm = thinking_model([DONE, SUFFICIENT, adjustment(bundle)])
    result = run_agent(
        run_id=RUN_ID, tools=FakeToolClient(bundle, RUN_ID), llm=llm, controls="off", tools_label="SIMULATED"
    )
    write_outputs(result, tmp_path)
    report = json.loads((tmp_path / "run_report.json").read_text())
    RunReport.model_validate(report)
    assert report["prompt_hash"] == prompt_hash() and report["tools"] == "SIMULATED"
    assert report["model"] == {
        "model": "qwen3:8b",
        "base_url": "localhost:11434",  # host only, never credentials
        "temperature": 0.0,
        "top_p": 1.0,
        "seed": 7,
        "max_tokens": 1024,
        "timeout_s": 120.0,
        "max_retries": 3,
        # KG-10 S1: what a model profile adds (none here: a bare --model run)
        "backend": "openai_compat",
        "profile": None,
        "profile_sha256": None,
        "reasoning": "off",
        "effort": None,
        "context_len": None,
        "digest": None,
        "extra_body": None,
        "think_switch": None,  # SH-07 #190: the declared soft switch (none without a profile)
    }
    assert report["counters"]["tokens"] == 3 * 120 and report["counters"]["model_calls"] == 3
    lines = (tmp_path / "trace.jsonl").read_text().splitlines()
    assert lines and all(json.loads(x)["kind"] in {"llm", "tool", "denial", "budget", "error"} for x in lines)
    everything = (tmp_path / "run_report.json").read_text() + "\n".join(lines)
    assert "SECRET-REASONING" not in everything and "<think>" not in everything


def test_KG_08_run_report_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        RunReport.model_validate({"run_id": RUN_ID, "chain_of_thought": "x"})


def test_KG_08_decide_schema_shows_the_contract_parameters_per_type():
    # T-AI-01 finding: with `parameters: object` the model could not see that ESCALATE needs `queue`.
    from sl_agent.decisions import decision_schema

    s = json.dumps(decision_schema())
    for needle in (
        '"queue"',
        '"OPERATIONS"',
        '"classification"',
        '"debit_account"',
        '"corrected_quantity"',
        '"ca_event_id"',
    ):
        assert needle in s, needle
    assert '"ESCALATE"' in s and '"INSUFFICIENT_EVIDENCE"' in s  # type and reason enums are spelled out
