"""OpenAI-compatible chat client (KG-08 A9): Ollama locally, vLLM on Explorer. Structured output via JSON-schema
`response_format`. Reasoning text a model emits (`<think>…</think>`, `reasoning_content`) is dropped, never stored:
the agent keeps a structured plan + justification, not hidden chain-of-thought (§10)."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from typing import Any

import httpx2
import openai

from sl_agent.llm import LlmReply, LlmSettings, ModelUnavailable

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_RETRYABLE = (
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.InternalServerError,
    openai.RateLimitError,
)


# Ollama aborts a generation that keeps repeating one token and answers HTTP 500 with this message. The model
# degenerated on this prompt: that is a model-output failure (the step's schema check and one repair handle it, and
# it counts against validity), not an unavailable endpoint. Retrying is pointless (same prompt, same seed, same loop),
# and calling it infrastructure would hide it from G1 and inflate FAILED_INFRA (KG-17 pilot, 2026-12-16).
_DEGENERATE = ("token repeat limit",)


def _degenerate(e: Exception) -> bool:
    return isinstance(e, openai.InternalServerError) and any(m in str(e) for m in _DEGENERATE)


def strip_reasoning(text: str) -> str:
    return _THINK.sub("", text).strip()


def with_switch(messages: list[dict[str, str]], switch: str | None) -> list[dict[str, str]]:
    """A copy with `switch` on the system message (a new leading one if there is none); the caller's list is kept."""
    if switch is None:
        return messages
    if messages and messages[0].get("role") == "system":
        return [{**messages[0], "content": f"{messages[0]['content']}\n{switch}"}, *messages[1:]]
    return [{"role": "system", "content": switch}, *messages]


class OpenAICompatLlm:
    usage_status = "REAL LLM RUN (endpoint-reported usage)"

    def __init__(
        self,
        settings: LlmSettings,
        *,
        http_client: httpx2.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        api_key: str | None = None,
    ) -> None:
        self.settings = settings
        self._sleep = sleep
        self._client = openai.OpenAI(
            base_url=settings.base_url,
            # A dedicated variable (review #90): an OPENAI_API_KEY in the environment is never sent to whatever
            # endpoint --base-url names (Ollama, or vLLM through a tunnel).
            # KG-10: a profile may name its own key variable; make_llm reads it and passes the value here.
            api_key=api_key or os.environ.get("SL_LLM_API_KEY", "local-no-key"),
            timeout=settings.timeout_s,
            max_retries=0,  # retries are ours, counted and logged
            http_client=http_client,
        )

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply:
        s = self.settings
        # SH-07: the profile's declared soft switch (e.g. Qwen3 `/no_think`; without it Ollama lets qwen3 think and
        # the hidden reasoning fills max_tokens). Only the hashed profile field counts, never the model name (#190).
        switch = s.think_switch
        kwargs: dict[str, Any] = {
            "model": s.model,
            "messages": with_switch(messages, switch),
            "max_tokens": s.max_tokens,
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "schema": schema}},
        }
        if s.temperature is not None:
            kwargs["temperature"] = s.temperature
        if s.top_p is not None:
            kwargs["top_p"] = s.top_p
        if s.seed is not None:
            kwargs["seed"] = s.seed
        if s.extra_body:  # KG-10 S9: e.g. vLLM chat_template_kwargs.enable_thinking=false (recorded in the profile)
            kwargs["extra_body"] = s.extra_body
        errors: list[str] = []
        for attempt in range(1, s.max_retries + 2):
            try:
                resp = self._client.chat.completions.create(**kwargs)
            except _RETRYABLE as e:
                errors.append(f"{type(e).__name__}: {e}"[:200])
                if _degenerate(e):  # model output, not infrastructure: an empty reply fails the schema check
                    meta = {
                        "finish_reason": "degenerate_repeat",
                        "retry_errors": errors,
                        "model_reported": s.model,
                        "think_switch": switch,
                        "usage_status": "VERIFY (aborted generation: the endpoint reports no usage)",
                    }
                    zero = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                    return LlmReply("", zero, attempt, meta)
                if attempt <= s.max_retries:
                    self._sleep(min(2.0 ** (attempt - 1), 8.0))
                    continue
                raise ModelUnavailable(f"{len(errors)} attempts failed: {errors[-1]}") from e
            choice = resp.choices[0]
            text = strip_reasoning(choice.message.content or "")
            u = resp.usage
            usage = {
                "prompt_tokens": u.prompt_tokens if u else 0,
                "completion_tokens": u.completion_tokens if u else 0,
                "total_tokens": u.total_tokens if u else 0,
            }
            meta = {
                "finish_reason": choice.finish_reason,
                "retry_errors": errors,
                "model_reported": resp.model,
                "think_switch": switch,
            }
            return LlmReply(text, usage, attempt, meta)
        raise ModelUnavailable("unreachable")  # pragma: no cover
