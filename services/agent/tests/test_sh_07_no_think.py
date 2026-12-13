"""SH-07 (§20 §10, T-AI-01): a qwen3 profile with reasoning = "off" sends Qwen3's `/no_think` soft switch.

Om's machine, 2026-12-13: on qwen3:4b via Ollama, B1 and B7 both ended schema_invalid with finish_reason=length.
Hidden reasoning filled max_tokens and the content was empty, because the profile's reasoning = "off" was recorded
but never reached the model. The switch is derived from settings the manifest already records (model + reasoning),
goes on the system message of the request only (the caller's list is not mutated), and is reported in reply.meta
so the trace shows what was sent. Other models and reasoning = "on" get nothing."""

import json

import httpx2
from sl_agent.llm import LlmSettings
from sl_agent.llm.openai_compat import OpenAICompatLlm


def _ok() -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "{}"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    )


def _send(model: str, messages: list[dict[str, str]], reasoning: str = "off"):
    seen: list[dict] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(req.read()))
        return _ok()

    s = LlmSettings(model=model, base_url="http://llm.test/v1", timeout_s=1, max_retries=0, reasoning=reasoning)
    llm = OpenAICompatLlm(s, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    reply = llm.complete(messages, {"type": "object"}, "step")
    return seen[0]["messages"], reply


def test_SH_07_qwen3_reasoning_off_appends_no_think_to_the_system_message():
    caller = [{"role": "system", "content": "You reconcile."}, {"role": "user", "content": "x"}]
    sent, reply = _send("qwen3:4b", caller)
    assert sent[0] == {"role": "system", "content": "You reconcile.\n/no_think"}
    assert sent[1] == {"role": "user", "content": "x"}
    assert caller[0]["content"] == "You reconcile."  # the caller's history is untouched
    assert reply.meta["think_switch"] == "/no_think"


def test_SH_07_qwen3_without_a_system_message_gets_one():
    sent, _ = _send("sl-qwen3-8b-16k", [{"role": "user", "content": "x"}])
    assert sent == [{"role": "system", "content": "/no_think"}, {"role": "user", "content": "x"}]


def test_SH_07_other_models_and_reasoning_on_send_no_switch():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "x"}]
    for model, reasoning in (("llama3.1:8b", "off"), ("qwen3:4b", "on")):
        sent, reply = _send(model, msgs, reasoning)
        assert sent == msgs, model
        assert reply.meta["think_switch"] is None
