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


def strip_reasoning(text: str) -> str:
    return _THINK.sub("", text).strip()


class OpenAICompatLlm:
    usage_status = "REAL LLM RUN (endpoint-reported usage)"

    def __init__(
        self,
        settings: LlmSettings,
        *,
        http_client: httpx2.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._sleep = sleep
        self._client = openai.OpenAI(
            base_url=settings.base_url,
            # A dedicated variable (review #90): an OPENAI_API_KEY in the environment is never sent to whatever
            # endpoint --base-url names (Ollama, or vLLM through a tunnel).
            api_key=os.environ.get("SL_LLM_API_KEY", "local-no-key"),
            timeout=settings.timeout_s,
            max_retries=0,  # retries are ours, counted and logged
            http_client=http_client,
        )

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply:
        s = self.settings
        kwargs: dict[str, Any] = {
            "model": s.model,
            "messages": messages,
            "temperature": s.temperature,
            "top_p": s.top_p,
            "max_tokens": s.max_tokens,
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "schema": schema}},
        }
        if s.seed is not None:
            kwargs["seed"] = s.seed
        errors: list[str] = []
        for attempt in range(1, s.max_retries + 2):
            try:
                resp = self._client.chat.completions.create(**kwargs)
            except _RETRYABLE as e:
                errors.append(f"{type(e).__name__}: {e}"[:200])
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
            meta = {"finish_reason": choice.finish_reason, "retry_errors": errors, "model_reported": resp.model}
            return LlmReply(text, usage, attempt, meta)
        raise ModelUnavailable("unreachable")  # pragma: no cover
