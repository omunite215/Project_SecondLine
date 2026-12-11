"""Cost, spend cap and client-side rate limit (KG-10 S7).

- Cost per call = usage times the profile's per-million-token prices, in Decimal (golden rule 2). Prices carry a
  source and a date and are VERIFY until checked on the provider's page at campaign time.
- The spend cap stops NEW runs, never one mid-run: `SpendLedger.may_start()` is checked before a run starts,
  and `add()` records the run's cost after it ends. A priced profile with no cap set refuses to start at all.
- `TokenBucket` spaces requests to the profile's `rate_limit_rpm`; a 429 with `retry-after` is still honoured
  by the client as an infrastructure retry.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from sl_agent.llm import LlmClient, LlmReply, LlmSettings

MTOK = Decimal(1_000_000)


class SpendCapReached(RuntimeError):
    """A new run would start at or above the campaign's cap, or the cap is unset. Nothing was sent."""


def call_cost(usage: dict[str, int], price: tuple[Decimal, Decimal]) -> Decimal:
    """USD for one call. Cache reads/writes are billed as input here (an over-estimate, so the cap stays safe)."""
    p_in, p_out = price
    tokens_in = (
        usage.get("prompt_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0)
    )
    return (Decimal(tokens_in) * p_in + Decimal(usage.get("completion_tokens", 0)) * p_out) / MTOK


@dataclass
class Meter:
    """Running totals for one run; `record()` is what the RunReport stores (decimal strings)."""

    price: tuple[Decimal, Decimal] | None
    price_source: str | None = None
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = field(default_factory=lambda: Decimal(0))

    def add(self, usage: dict[str, int]) -> None:
        self.calls += 1
        self.prompt_tokens += usage.get("prompt_tokens", 0)
        self.completion_tokens += usage.get("completion_tokens", 0)
        if self.price is not None:
            self.cost_usd += call_cost(usage, self.price)

    def record(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_usd": str(self.cost_usd) if self.price is not None else None,
            "price_source": self.price_source,
            "label": "VERIFY (list prices from the profile; not an invoice)" if self.price is not None else None,
        }


class SpendLedger:
    """One JSON file per campaign and profile: `{"profile", "cap_usd", "spent_usd", "runs"}` (decimal strings)."""

    def __init__(self, path: Path, *, profile: str, cap: Decimal | None) -> None:
        self.path, self.profile, self.cap = path, profile, cap

    def spent(self) -> Decimal:
        if not self.path.exists():
            return Decimal(0)
        d = json.loads(self.path.read_text(encoding="utf-8"))
        if d.get("profile") != self.profile:
            raise SpendCapReached(f"{self.path} belongs to profile {d.get('profile')!r}, not {self.profile!r}")
        return Decimal(d["spent_usd"])

    def may_start(self) -> None:
        if self.cap is None:
            raise SpendCapReached(
                f"profile {self.profile!r} has no spend_cap_usd set; Kunal sets it in profiles.toml before any run"
            )
        spent = self.spent()
        if spent >= self.cap:
            raise SpendCapReached(f"profile {self.profile!r}: spent {spent} USD ≥ cap {self.cap} USD")

    def add(self, cost: Decimal) -> Decimal:
        spent = self.spent() + cost
        runs = 0
        if self.path.exists():
            runs = int(json.loads(self.path.read_text(encoding="utf-8")).get("runs", 0))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"profile": self.profile, "cap_usd": str(self.cap), "spent_usd": str(spent), "runs": runs + 1},
                indent=1,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)  # atomic: a crash never leaves a half-written ledger
        return spent


class TokenBucket:
    """At most `rpm` requests per minute, smoothed (capacity 1): `wait()` sleeps until the next slot."""

    def __init__(
        self,
        rpm: int | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = 60.0 / rpm if rpm else 0.0
        self.clock, self.sleep = clock, sleep
        self.next_at: float | None = None

    def wait(self) -> float:
        if not self.interval:
            return 0.0
        now = self.clock()
        delay = 0.0 if self.next_at is None else max(0.0, self.next_at - now)
        if delay:
            self.sleep(delay)
        self.next_at = max(now, self.next_at or now) + self.interval
        return delay


class MeteredLlm:
    """Wraps any LlmClient and feeds every reply's usage into a Meter. `run_agent` stores `meter.record()`."""

    def __init__(self, inner: LlmClient, meter: Meter) -> None:
        self.inner, self.meter = inner, meter
        self.settings: LlmSettings = inner.settings
        # KG-13: keep the inner client's usage source (SIMULATED / REAL LLM RUN) visible to run_agent; without it
        # the run's cost block would fall back to "VERIFY (unknown usage source)".
        status = getattr(inner, "usage_status", None)
        if status is not None:
            self.usage_status: str = status

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> LlmReply:
        reply = self.inner.complete(messages, schema, name)
        self.meter.add(reply.usage)
        return reply
