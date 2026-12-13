"""LlmClient port (KG-08 A9). The graph asks for one structured decision per call; the client returns the raw text
(validation happens in the graph so schema errors are recorded) plus usage. Infrastructure failures are retried
inside the client with the same inputs; a bad answer is never re-rolled."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


class ModelUnavailable(Exception):
    """The model endpoint failed after the infrastructure retries (timeout, connection, 5xx, rate limit)."""


@dataclass(frozen=True)
class LlmSettings:
    model: str
    base_url: str = "http://localhost:11434/v1"
    temperature: float | None = 0.0  # None = not sent (the Anthropic API rejects sampling parameters)
    top_p: float | None = 1.0
    seed: int | None = None
    max_tokens: int = 1024
    timeout_s: float = 120.0
    max_retries: int = 3  # infrastructure retries after the first attempt
    # KG-10 S1: what a model profile adds. Recorded in every trace event and the RunReport; never a secret.
    backend: str = "openai_compat"
    profile: str | None = None
    profile_sha256: str | None = None
    reasoning: str = "off"
    effort: str | None = None
    context_len: int | None = None
    digest: str | None = None  # Ollama model digest / vLLM weights revision actually served
    extra_body: dict[str, Any] | None = None
    # SH-07 review #190: a soft switch appended to the system message (Qwen3 `/no_think`). Declared in the profile
    # (so inside profile_sha256), never inferred from the model name; None = nothing appended.
    think_switch: str | None = None

    def record(self) -> dict[str, Any]:
        """What goes into the trace: settings, and the endpoint's host only (never credentials)."""
        d = asdict(self)
        d["base_url"] = self.base_url.split("//", 1)[-1].split("/", 1)[0]
        return d


@dataclass(frozen=True)
class LlmReply:
    text: str
    usage: dict[str, int]
    attempts: int = 1
    meta: dict[str, Any] = field(default_factory=dict)


class LlmClient(Protocol):
    settings: LlmSettings
    # KG-13: a client may set `usage_status` (where its token usage comes from); run_agent records it with the
    # cost, and a client without one is labelled VERIFY.

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply: ...


class FakeLlm:
    """Scripted replies for tests: a dict/list is returned as JSON text, a str verbatim, an Exception raised."""

    usage_status = "SIMULATED (FakeLlm token estimate: characters/4)"

    def __init__(self, replies: list[Any], settings: LlmSettings | None = None) -> None:
        self.replies = list(replies)
        self.settings = settings or LlmSettings(model="fake-llm")
        self.calls: list[dict[str, Any]] = []

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply:
        self.calls.append({"name": name, "messages": messages, "schema": schema})
        if not self.replies:
            raise ModelUnavailable("FakeLlm has no scripted reply left")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        prompt = sum(len(m["content"]) for m in messages) // 4 + 1
        completion = len(text) // 4 + 1
        usage = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}
        return LlmReply(text, usage)
