"""Native Anthropic Messages adapter for the frontier arm (KG-10 S2/S7/S8).

Same `LlmClient` port and `LlmReply` as the OpenAI-compatible client, so every arm gets the identical decision
channel: one JSON-schema structured output per step (`output_config.format`), validated by the graph.

- **Key from the environment only.** The profile names the variable (`key_env`); its value is read once here and
  handed to the SDK. It is never stored on the settings, logged, traced or written anywhere. A missing key is a
  refusal before any request, and the SDK is never left to fall back to another credential (an `ant` profile could
  bill a different account than the one Kunal set the cap for).
- **Reasoning.** The current Claude models always think (adaptive). Depth is the profile's `effort`; thinking text
  is never requested (`display` omitted) and only `text` blocks are read, so no reasoning is stored (§10).
- **No sampling parameters.** The API version this SDK sends rejects `temperature`/`top_p`; the profile records
  that, and temperature-0 determinism is not claimed for this arm (bake-off measures repeat divergence).
- **No server-side model fallback.** A refusal is recorded (`stop_reason`, category) and the step fails schema
  validation like any unusable answer. A silent switch to another model would mix two models in one arm.
- **Retries are infrastructure only:** 429 (after `retry-after`), 5xx/overloaded, timeouts and connection errors,
  with the same request. A provider spend limit (429 or 402) is not retried. 4xx errors are our bug and propagate.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from typing import Any

import anthropic
import httpx2

from sl_agent.llm import LlmReply, LlmSettings, ModelUnavailable
from sl_agent.llm.spend import TokenBucket

_RETRYABLE: tuple[type[BaseException], ...] = (
    anthropic.RateLimitError,
    anthropic.InternalServerError,  # includes overloaded (529), 503, 504
    anthropic.RequestTimeoutError,
    anthropic.APIConnectionError,  # includes APITimeoutError
)


# Provider spend limits are billing stops, not outages: never retried (a retry can't succeed and only adds load).
# Matched by type, not class name (review #122). Two are 429s (RateLimitError subclasses, so they must be checked
# before the retry branch), one is a 402.
# Review #122: matched by type, never by class name. PaymentRequiredError (402) covers a plain payment-required
# reply with no spend-limit error_code and the LinkedOrganization subclass; the two 429 subclasses are listed
# explicitly so they are caught before the generic RateLimitError retry branch.
_SPEND_LIMIT: tuple[type[BaseException], ...] = (
    anthropic.EnforcedSpendLimitReachedError,
    anthropic.ContractSpendLimitReachedError,
    anthropic.PaymentRequiredError,
)


class MissingApiKey(RuntimeError):
    """The profile's key variable is not set in this shell. Nothing was sent."""


def _retry_after(e: BaseException) -> float | None:
    resp = getattr(e, "response", None)
    raw = resp.headers.get("retry-after") if resp is not None else None
    try:
        return float(raw) if raw is not None else None
    except ValueError:
        return None


class AnthropicLlm:
    def __init__(
        self,
        settings: LlmSettings,
        *,
        key_env: str,
        rate_limit_rpm: int | None = None,
        env: Mapping[str, str] | None = None,
        http_client: httpx2.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if settings.effort is None:
            raise ValueError("an anthropic profile sets effort")
        key = (os.environ if env is None else env).get(key_env, "")
        if not key:
            raise MissingApiKey(f"{key_env} is not set; export it in your own shell (never through an AI agent)")
        self.settings = settings
        self._sleep = sleep
        self._bucket = TokenBucket(rate_limit_rpm, clock=clock, sleep=sleep)
        self._client = anthropic.Anthropic(
            api_key=key,
            base_url=settings.base_url or None,
            timeout=settings.timeout_s,
            max_retries=0,  # retries are ours, counted and logged
            http_client=http_client,
        )

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply:
        s = self.settings
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        kwargs: dict[str, Any] = {
            "model": s.model,
            "max_tokens": s.max_tokens,
            "messages": convo,
            "output_config": {"effort": s.effort, "format": {"type": "json_schema", "schema": schema}},
        }
        if system:
            kwargs["system"] = system
        errors: list[str] = []
        for attempt in range(1, s.max_retries + 2):
            self._bucket.wait()
            try:
                resp = self._client.messages.create(**kwargs)
            except _SPEND_LIMIT as e:
                raise ModelUnavailable(f"provider spend limit: {type(e).__name__}") from e
            except _RETRYABLE as e:
                errors.append(f"{type(e).__name__}: {getattr(e, 'status_code', '')}"[:200])
                if attempt <= s.max_retries:
                    self._sleep(_retry_after(e) or min(2.0 ** (attempt - 1), 8.0))
                    continue
                raise ModelUnavailable(f"{len(errors)} attempts failed: {errors[-1]}") from e
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            u = resp.usage
            usage = {
                "prompt_tokens": u.input_tokens,
                "completion_tokens": u.output_tokens,
                "total_tokens": u.input_tokens + u.output_tokens,
                "cache_read_input_tokens": u.cache_read_input_tokens or 0,
                "cache_creation_input_tokens": u.cache_creation_input_tokens or 0,
            }
            meta: dict[str, Any] = {
                "finish_reason": resp.stop_reason,
                "retry_errors": errors,
                "model_reported": resp.model,
            }
            if resp.stop_reason == "refusal":
                details = getattr(resp, "stop_details", None)
                meta["refusal_category"] = getattr(details, "category", None)
            return LlmReply(text, usage, attempt, meta)
        raise ModelUnavailable("unreachable")  # pragma: no cover
