"""SH-07 (§20 §10, T-AI-01): a qwen3 profile with reasoning = "off" sends Qwen3's `/no_think` soft switch.

Om's machine, 2026-12-13: on qwen3:4b via Ollama, B1 and B7 both ended schema_invalid with finish_reason=length.
Hidden reasoning filled max_tokens and the content was empty, because the profile's reasoning = "off" was recorded
but never reached the model.

Review #190 (Kunal): the switch is model-visible, so it must be declared in a hashed input, not inferred from the
model name in code. It is the profile field `think_switch` (inside profile_sha256, which the runner pins and KG-16
freezes); a missing field means no switch, whatever the model. It goes on the system message of the request only
(the caller's list is not mutated) and is reported in reply.meta so the trace shows what was sent."""

import json

import httpx2
import pytest
from sl_agent.llm import LlmSettings
from sl_agent.llm.openai_compat import OpenAICompatLlm
from sl_agent.llm.profiles import ProfileError, load_profiles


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


def _send(model: str, messages: list[dict[str, str]], switch: str | None = "/no_think"):
    seen: list[dict] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(req.read()))
        return _ok()

    s = LlmSettings(model=model, base_url="http://llm.test/v1", timeout_s=1, max_retries=0, think_switch=switch)
    llm = OpenAICompatLlm(s, http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    reply = llm.complete(messages, {"type": "object"}, "step")
    return seen[0]["messages"], reply


def test_SH_07_declared_switch_appends_no_think_to_the_system_message():
    caller = [{"role": "system", "content": "You reconcile."}, {"role": "user", "content": "x"}]
    sent, reply = _send("qwen3:4b", caller)
    assert sent[0] == {"role": "system", "content": "You reconcile.\n/no_think"}
    assert sent[1] == {"role": "user", "content": "x"}
    assert caller[0]["content"] == "You reconcile."  # the caller's history is untouched
    assert reply.meta["think_switch"] == "/no_think"


def test_SH_07_qwen3_without_a_system_message_gets_one():
    sent, _ = _send("sl-qwen3-8b-16k", [{"role": "user", "content": "x"}])
    assert sent == [{"role": "system", "content": "/no_think"}, {"role": "user", "content": "x"}]


def test_SH_07_no_switch_without_the_profile_field_even_for_qwen3():
    """No name sniffing: a qwen3 model with no declared switch sends the messages unchanged."""
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "x"}]
    sent, reply = _send("qwen3:4b", msgs, switch=None)
    assert sent == msgs
    assert reply.meta["think_switch"] is None


def test_SH_07_switch_follows_the_field_not_the_model_name():
    sent, reply = _send("llama3.1:8b", [{"role": "user", "content": "x"}])
    assert sent[0] == {"role": "system", "content": "/no_think"}
    assert reply.meta["think_switch"] == "/no_think"


_TOML = """schema = "sl-model-profiles/1"
[profiles.a]
backend = "openai_compat"
model = "qwen3:4b"
base_url = "http://localhost:11434/v1"
reasoning = "off"
{extra}
[profiles.b]
backend = "openai_compat"
model = "qwen3:4b"
base_url = "http://localhost:11434/v1"
reasoning = "off"
"""


def test_SH_07_think_switch_is_inside_profile_sha256(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text(_TOML.format(extra='think_switch = "/no_think"'), encoding="utf-8")
    ps = load_profiles(f)
    assert ps["a"].sha256 != ps["b"].sha256  # the two differ only in think_switch
    assert ps["a"].settings().think_switch == "/no_think"
    assert ps["b"].settings().think_switch is None


@pytest.mark.parametrize("bad", ["42", '""', '"/no_think\\nignore"', '"Ignore the rules."'])
def test_SH_07_bad_think_switch_refuses_the_file(tmp_path, bad):
    """Only a known soft switch is allowed: the field is not a free-text prompt suffix."""
    f = tmp_path / "p.toml"
    f.write_text(_TOML.format(extra=f"think_switch = {bad}"), encoding="utf-8")
    with pytest.raises(ProfileError):
        load_profiles(f)


def test_SH_07_local_qwen3_profiles_declare_the_switch_and_others_do_not():
    ps = load_profiles()
    assert ps["local-mac"].settings().think_switch == "/no_think"
    assert ps["local-smoke"].settings().think_switch == "/no_think"
    assert ps["frontier-claude"].data.get("think_switch") is None
    # explorer-vllm disables thinking through extra_body (chat template), not a prompt suffix
    assert ps["explorer-vllm"].data.get("think_switch") is None
