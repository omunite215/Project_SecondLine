"""KG-13 LLM cost (MET-09, REQ-014). Money is Decimal, stored as a string, rounded HALF_EVEN to micro-dollars.

A price is never guessed: a model without a row in the price table has cost `null` with the reason stated, never
"0". The committed table is empty (PLANNED): KG-10 adds the frontier arm's prices with their source and date, and a
local/vLLM model is priced by GPU time (KG-10 / MET-09 GPU throughput), not per token."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

MICRO = Decimal("0.000001")
MTOK = Decimal(1_000_000)


class PriceError(ValueError):
    """The price table is malformed (a float, a negative price, a missing field): fail closed."""


@dataclass(frozen=True)
class Price:
    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal
    source: str  # where the number came from (a pricing page + retrieval date), recorded with every cost


def _dec(v: Any, where: str) -> Decimal:
    if not isinstance(v, str):
        raise PriceError(f"{where}: price must be a decimal string, got {type(v).__name__}")
    try:
        d = Decimal(v)
    except InvalidOperation as e:
        raise PriceError(f"{where}: not a decimal: {v!r}") from e
    if not d.is_finite() or d < 0:
        raise PriceError(f"{where}: price must be finite and >= 0")
    return d


def _no_float(s: str) -> Any:
    raise PriceError(f"float literal {s} in price table; write prices as strings")


def load_prices(path: Path) -> dict[str, Price]:
    raw = json.loads(path.read_text(encoding="utf-8"), parse_float=_no_float)
    models = raw.get("models")
    if not isinstance(models, dict):
        raise PriceError("price table needs a `models` object")
    out: dict[str, Price] = {}
    for name, row in models.items():
        if not isinstance(row, dict) or set(row) != {"input_usd_per_mtok", "output_usd_per_mtok", "source"}:
            raise PriceError(f"{name}: needs exactly input_usd_per_mtok, output_usd_per_mtok, source")
        if not isinstance(row["source"], str) or not row["source"].strip():
            raise PriceError(f"{name}: source is required")
        out[name] = Price(
            _dec(row["input_usd_per_mtok"], f"{name}.input"), _dec(row["output_usd_per_mtok"], f"{name}.output"),
            row["source"],
        )  # fmt: skip
    return out


def cost_usd(price: Price, prompt_tokens: int, completion_tokens: int) -> Decimal:
    raw = (
        Decimal(prompt_tokens) * price.input_usd_per_mtok + Decimal(completion_tokens) * price.output_usd_per_mtok
    ) / MTOK
    return raw.quantize(MICRO, rounding=ROUND_HALF_EVEN)


def micro_usd(d: Decimal) -> int:
    """For the metric only (OTel counters take numbers): an exact integer count of micro-dollars, never a float."""
    return int((d / MICRO).to_integral_value(rounding=ROUND_HALF_EVEN))


class CostLedger:
    """Per-run usage + cost accumulator. `record()` goes into the RunReport."""

    def __init__(self, model: str, prices: Mapping[str, Price], status: str) -> None:
        self.model = model
        self.price = prices.get(model)
        self.status = status
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.llm_retries = 0
        self.llm_failures = 0
        self.usd = Decimal("0")

    def add(self, prompt_tokens: int, completion_tokens: int) -> Decimal | None:
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        if self.price is None:
            return None
        c = cost_usd(self.price, prompt_tokens, completion_tokens)
        self.usd += c
        return c

    def record(self) -> dict[str, Any]:
        priced = self.price is not None
        return {
            "status": self.status,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "llm_retries": self.llm_retries,
            "llm_failures": self.llm_failures,
            "usd": str(self.usd.quantize(MICRO)) if priced else None,
            "price_source": self.price.source if self.price is not None else None,
            "note": None if priced else f"n/a (no price row for model {self.model!r})",
            # A resumed run reports each invocation separately; the runner (KG-15) sums the segments.
            "scope": "this invocation",
        }
