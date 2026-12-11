"""KG-10 S2/S7/S8/S9: the native frontier adapter sends one JSON-schema structured output per step with the
profile's effort and no sampling parameters, reads only text blocks, retries infrastructure failures only,
records refusals without switching model, and never lets the key out."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from sl_agent.llm import LlmSettings, ModelUnavailable
from sl_agent.llm.anthropic_native import AnthropicLlm, MissingApiKey

KEY = "test-key-not-real-123"
SETTINGS = LlmSettings(
    model="claude-opus-5-5",
    base_url="https://api.anthropic.test",
    temperature=None,
    top_p=None,
    max_tokens=16000,
    max_retries=2,
    backend="anthropic",
    effort="medium",
    reasoning="adaptive",
)
SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"], "additionalProperties": False}
MSGS = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "case"}]


def message(text: str = '{"a": "x"}', stop: str = "end_turn", **extra: Any) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": text}],
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 200,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
        **extra,
    }


def client(responses: list[httpx2.Response], log: list[httpx2.Request], sleeps: list[float] | None = None):
    def handler(req: httpx2.Request) -> httpx2.Response:
        log.append(req)
        return responses.pop(0)

    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    return AnthropicLlm(
        SETTINGS,
        key_env="SL_FRONTIER_API_KEY",
        env={"SL_FRONTIER_API_KEY": KEY},
        http_client=http,
        sleep=(sleeps.append if sleeps is not None else lambda s: None),
    )


def test_KG_10_request_shape_structured_output_effort_no_sampling():
    log: list[httpx2.Request] = []
    reply = client([httpx2.Response(200, json=message())], log).complete(MSGS, SCHEMA, "decide")
    body = json.loads(log[0].content)
    assert body["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}}
    assert body["system"] == "SYS" and body["messages"] == [{"role": "user", "content": "case"}]
    assert not {"temperature", "top_p", "top_k", "thinking", "fallbacks"} & set(body)
    assert KEY in log[0].headers["authorization"] and log[0].headers["anthropic-version"] == "2026-10-21"
    assert reply.text == '{"a": "x"}'  # thinking blocks are never read
    assert reply.usage == {
        "prompt_tokens": 1000,
        "completion_tokens": 200,
        "total_tokens": 1200,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }
    assert reply.meta["model_reported"] == "claude-opus-5-5" and reply.meta["finish_reason"] == "end_turn"


def test_KG_10_rate_limit_and_overload_are_infra_retries_honouring_retry_after():
    log: list[httpx2.Request] = []
    sleeps: list[float] = []
    err = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}
    over = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
    responses = [
        httpx2.Response(429, json=err, headers={"retry-after": "7"}),
        httpx2.Response(529, json=over),
        httpx2.Response(200, json=message()),
    ]
    reply = client(responses, log, sleeps).complete(MSGS, SCHEMA, "decide")
    assert reply.attempts == 3 and sleeps[0] == 7.0 and len(log) == 3
    assert json.loads(log[0].content) == json.loads(log[2].content)  # same inputs, never a re-roll


def test_KG_10_persistent_outage_is_model_unavailable():
    log: list[httpx2.Request] = []
    err = {"type": "error", "error": {"type": "api_error", "message": "down"}}
    with pytest.raises(ModelUnavailable, match="3 attempts"):
        client([httpx2.Response(500, json=err) for _ in range(3)], log).complete(MSGS, SCHEMA, "decide")


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (429, "enforced_spend_limit_reached"),
        (429, "contract_spend_limit_reached"),
        (402, "linked_organization_spend_limit_reached"),
    ],
)
def test_KG_10_provider_spend_limit_is_not_retried(status, kind):
    """Review #122: a provider spend limit is matched by exception type (not class name) and never retried; it
    is an infrastructure stop (ModelUnavailable), so the run is excluded, never graded."""
    log: list[httpx2.Request] = []
    sleeps: list[float] = []
    # The SDK picks the typed class from `error.details.error_code` (anthropic 2.14 `_error_classes`).
    base = "rate_limit_error" if status == 429 else "payment_required_error"
    err = {"type": "error", "error": {"type": base, "message": "limit reached", "details": {"error_code": kind}}}
    responses = [httpx2.Response(status, json=err) for _ in range(3)]
    with pytest.raises(ModelUnavailable, match="spend limit"):
        client(responses, log, sleeps).complete(MSGS, SCHEMA, "decide")
    assert len(log) == 1 and sleeps == []


def test_KG_10_plain_402_without_error_code_is_a_spend_stop():
    """Review #122 nit: a 402 with no spend-limit `error_code` is still a billing stop, never a raw escape or a
    retry."""
    log: list[httpx2.Request] = []
    sleeps: list[float] = []
    err = {"type": "error", "error": {"type": "payment_required_error", "message": "payment required"}}
    with pytest.raises(ModelUnavailable, match="spend limit: PaymentRequiredError"):
        client([httpx2.Response(402, json=err) for _ in range(3)], log, sleeps).complete(MSGS, SCHEMA, "decide")
    assert len(log) == 1 and sleeps == []


@pytest.mark.parametrize("base", ["EnforcedSpendLimitReachedError", "ContractSpendLimitReachedError"])
def test_KG_10_spend_limit_matched_by_type_not_by_name(base):
    """Review #122 nit: a subclass whose name says nothing about spend limits must still stop, which a class-name
    check would miss and send down the generic 429 retry branch."""
    import anthropic

    parent = getattr(anthropic, base)
    renamed = type("Quux", (parent,), {})
    resp = httpx2.Response(429, request=httpx2.Request("POST", "https://api.invalid/v1/messages"))
    llm = client([], [])
    calls: list[int] = []

    def boom(**_kw: Any) -> Any:
        calls.append(1)
        raise renamed("limit", response=resp, body=None)

    llm._client.messages.create = boom  # type: ignore[method-assign]
    with pytest.raises(ModelUnavailable, match="spend limit: Quux"):
        llm.complete(MSGS, SCHEMA, "decide")
    assert calls == [1]


def test_KG_10_bad_request_is_our_bug_and_not_retried():
    import anthropic

    log: list[httpx2.Request] = []
    err = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad schema"}}
    with pytest.raises(anthropic.BadRequestError):
        client([httpx2.Response(400, json=err)], log).complete(MSGS, SCHEMA, "decide")
    assert len(log) == 1


def test_KG_10_refusal_is_recorded_not_rerouted():
    log: list[httpx2.Request] = []
    refused = message(text="", stop="refusal", stop_details={"type": "refusal", "category": None, "explanation": "x"})
    reply = client([httpx2.Response(200, json=refused)], log).complete(MSGS, SCHEMA, "decide")
    assert reply.meta["finish_reason"] == "refusal" and reply.text == "" and len(log) == 1


def test_KG_10_missing_key_refuses_before_any_request():
    with pytest.raises(MissingApiKey):
        AnthropicLlm(SETTINGS, key_env="SL_FRONTIER_API_KEY", env={})


def test_KG_10_key_never_in_errors_or_settings_record():
    log: list[httpx2.Request] = []
    err = {"type": "error", "error": {"type": "api_error", "message": "down"}}
    with pytest.raises(ModelUnavailable) as ei:
        client([httpx2.Response(500, json=err) for _ in range(3)], log).complete(MSGS, SCHEMA, "decide")
    assert KEY not in str(ei.value) and KEY not in json.dumps(SETTINGS.record())
