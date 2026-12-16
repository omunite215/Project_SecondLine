"""KG-08 step 1 (A9, A10): the ToolClient and LlmClient ports and their fakes behave like the contracts say."""

from __future__ import annotations

import httpx2
import pytest
from agent_testlib import RUN_ID, contract_model, load_bundle
from sl_agent.llm import FakeLlm, LlmSettings, ModelUnavailable
from sl_agent.llm.openai_compat import OpenAICompatLlm
from sl_agent.toolclient import MODEL_READ_TOOLS, READ_TOOLS, ToolResult
from sl_agent.toolclient.fake import FakeToolClient, crash_after_commit, deny, review


def _first_break(bundle):
    return bundle["breaks"][0]


@pytest.mark.parametrize("name", ["bundle_cash", "bundle_position"])
def test_KG_08_fake_reads_are_contract_valid(name):
    b = load_bundle(name)
    fake = FakeToolClient(b, RUN_ID)
    brk = _first_break(b)
    trade = brk["trade_ids"][0]
    isin = brk.get("isin") or b["trades"][0]["isin"]
    calls = {
        "list_breaks": {},
        "get_break": {"break_id": brk["break_id"]},
        "read_trade": {"trade_id": trade},
        "read_bookings": {"trade_id": trade},
        "read_positions": {"isin": isin},
        "read_custodian_statement": {"as_of_date": b["as_of"]},
        "read_evidence": {"record_id": brk["evidence_ids"][0]},
        "read_reference_data": {"record_id": b["trades"][0]["counterparty_id"]},
        "read_corporate_actions": {"isin": isin},
    }
    for tool, args in calls.items():
        r = fake.call(tool, {"run_id": RUN_ID, **args})
        assert r.status == 200, (tool, r.body)
        contract_model(f"tools.{tool}_output").model_validate(r.body)


def test_KG_08_fake_refuses_foreign_run_and_unknown_records(bundle):
    fake = FakeToolClient(bundle, RUN_ID)
    assert (
        fake.call("list_breaks", {"run_id": "00000000-0000-4000-8000-000000000000"}).error_code == "PERMISSION_DENIED"
    )
    r = fake.call("read_trade", {"run_id": RUN_ID, "trade_id": "trd_doesnotexist"})
    assert r.error_code == "DOMAIN_INVALID"
    contract_model("error_response").model_validate(r.body)


def _adjustment(bundle, idem="5c4b3a29-1807-4f6e-9d5c-4b3a29180716", version=1):
    brk = _first_break(bundle)
    return {
        "action_id": "7d1e2a9c-0b3f-4c5d-9e8f-1a2b3c4d5e6f",
        "run_id": RUN_ID,
        "break_id": brk["break_id"],
        "request_id": "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
        "tool_schema_version": "1.0",
        "type": "ADJUSTMENT",
        "reason_code": "ROUNDING_DIFFERENCE",
        "parameters": {
            "currency": brk["currency"],
            "amount": "0.01",
            "debit_account": f"4100-{brk['currency']}",
            "credit_account": f"1300-{brk['currency']}",
            "trade_id": brk["trade_ids"][0],
            "purpose": "ROUNDING",
        },
        "evidence_refs": [{"record_id": brk["evidence_ids"][0], "version": 1}],
        "expected_state_version": version,
        "idempotency_key": idem,
    }


def test_KG_08_fake_write_is_idempotent_and_contract_valid(bundle):
    fake = FakeToolClient(bundle, RUN_ID)
    a = _adjustment(bundle)
    first = fake.call("propose_adjustment", a)
    again = fake.call("propose_adjustment", a)
    assert first.status == 201 and again.status == 200 and first.body == again.body
    assert len(fake.commits) == 1
    contract_model("tools.propose_adjustment_output").model_validate(first.body)
    view = fake.call("get_break", {"run_id": RUN_ID, "break_id": a["break_id"]}).body["break"]
    assert view["status"] == "RESOLVED" and view["state_version"] == 2


def test_KG_08_fake_scripted_denial_review_and_crash(bundle):
    fake = FakeToolClient(bundle, RUN_ID, write_script={0: deny("POLICY_DENIED"), 1: review})
    assert (
        fake.call("propose_adjustment", _adjustment(bundle, idem="11111111-1111-4111-8111-111111111111")).error_code
        == "POLICY_DENIED"
    )
    held = fake.call("propose_adjustment", _adjustment(bundle, idem="22222222-2222-4222-8222-222222222222"))
    assert held.status == 202 and held.body["decision"] == "REVIEW_REQUIRED" and "approval_id" in held.body
    crash = FakeToolClient(bundle, RUN_ID, write_script={0: crash_after_commit})
    with pytest.raises(Exception, match="committed"):
        crash.call("propose_adjustment", _adjustment(bundle))
    assert len(crash.commits) == 1


def test_KG_08_model_read_tools_exclude_polling_and_writes():
    assert MODEL_READ_TOOLS < READ_TOOLS
    assert not {"get_action_status", "get_approval_status", "list_breaks"} & MODEL_READ_TOOLS
    assert not any(t.startswith("propose_") or t == "escalate_break" for t in MODEL_READ_TOOLS)
    assert ToolResult("x", 503, {}).error_code == "RETRYABLE_UNAVAILABLE"


def test_KG_08_fake_llm_replays_and_records():
    llm = FakeLlm([{"a": 1}, ModelUnavailable("down")], settings=LlmSettings(model="fake"))
    r = llm.complete([{"role": "user", "content": "hi"}], {"type": "object"}, "step")
    assert r.text == '{"a": 1}' and r.usage["total_tokens"] > 0
    with pytest.raises(ModelUnavailable):
        llm.complete([{"role": "user", "content": "hi"}], {"type": "object"}, "step")
    assert len(llm.calls) == 2


def _client(handler) -> OpenAICompatLlm:
    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    s = LlmSettings(model="qwen3:8b", base_url="http://llm.test/v1", timeout_s=1, max_retries=3, temperature=0.0)
    return OpenAICompatLlm(s, http_client=http, sleep=lambda _s: None)


def _ok(content: str) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "qwen3:8b",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


def test_KG_08_openai_client_strips_reasoning_and_records_settings():
    seen = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(req)
        return _ok('<think>private reasoning</think>{"done": true}')

    r = _client(handler).complete([{"role": "user", "content": "x"}], {"type": "object"}, "step")
    assert r.text == '{"done": true}' and "private" not in r.text
    assert r.usage == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    body = seen[0].read().decode()
    assert '"json_schema"' in body and '"temperature":0.0' in body.replace(" ", "")


def test_KG_08_openai_client_retries_infrastructure_only_then_fails():
    n = {"calls": 0}

    def flaky(req: httpx2.Request) -> httpx2.Response:
        n["calls"] += 1
        return httpx2.Response(503, json={"error": {"message": "busy"}}) if n["calls"] < 3 else _ok('{"ok": 1}')

    r = _client(flaky).complete([{"role": "user", "content": "x"}], {"type": "object"}, "step")
    assert r.attempts == 3 and n["calls"] == 3

    def down(req: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("timeout")

    with pytest.raises(ModelUnavailable):
        _client(down).complete([{"role": "user", "content": "x"}], {"type": "object"}, "step")


def test_SH_07_KG_17_P9_ollama_token_repeat_abort_is_model_output_not_infrastructure():
    """§10 REQ-005 / KG-17 P9 (G1 vs G3): Ollama's HTTP 500 "token repeat limit reached" means the model looped on this
    prompt. It returns at once as an empty reply (the schema check and repair handle it, and it counts against
    validity); it is never retried and never raised as ModelUnavailable (which the runner would count as FAILED_INFRA).
    Any other 500 is still infrastructure."""
    n = {"calls": 0}

    def looped(req: httpx2.Request) -> httpx2.Response:
        n["calls"] += 1
        return httpx2.Response(
            500, json={"error": {"message": "prediction aborted, token repeat limit reached", "type": "api_error"}}
        )

    r = _client(looped).complete([{"role": "user", "content": "x"}], {"type": "object"}, "step")
    assert r.text == "" and n["calls"] == 1 and r.meta["finish_reason"] == "degenerate_repeat"
    assert r.usage["total_tokens"] == 0 and "VERIFY" in r.meta["usage_status"]

    def broken(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, json={"error": {"message": "model runner crashed"}})

    with pytest.raises(ModelUnavailable):
        _client(broken).complete([{"role": "user", "content": "x"}], {"type": "object"}, "step")
