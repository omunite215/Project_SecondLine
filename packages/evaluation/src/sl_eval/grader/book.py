"""Decimal state arithmetic for the grader (G3, G5). A key is (CASH, account, currency) or (SEC, account, isin).

Signs follow the ledger: cash debit-positive, securities quantity-positive. `ns_export` carries no positions,
and positions are projections of security lines (OM-04), so cash and securities are what the grader compares.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any

CASH = "cash"
SEC = "sec"
Key = tuple[str, str, str]
State = dict[Key, Decimal]


def unit(k: Key) -> str:
    """Distance unit: the currency for cash, the ISIN for securities (no FX netting, no cross-instrument sums)."""
    return k[2]


def balances(export: Mapping[str, Any]) -> State:
    out: State = {}
    for c in export["cash_balances"]:
        out[(CASH, c["account"], c["currency"])] = Decimal(c["balance"])
    for s in export["security_balances"]:
        out[(SEC, s["account"], s["isin"])] = Decimal(s["quantity"])
    return out


def lines_delta(d: Mapping[str, Any]) -> State:
    """A state_delta / commit body (`cash[]`, `securities[]` of signed deltas) → per-key Decimal sums."""
    out: State = {}
    for c in d.get("cash", []):
        k = (CASH, c["account"], c["currency"])
        out[k] = out.get(k, Decimal(0)) + Decimal(c["delta"])
    for s in d.get("securities", []):
        k = (SEC, s["account"], s["isin"])
        out[k] = out.get(k, Decimal(0)) + Decimal(s["delta"])
    return out


def add(a: Mapping[Key, Decimal], b: Mapping[Key, Decimal]) -> State:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, Decimal(0)) + v
    return out


def diff(after: Mapping[Key, Decimal], before: Mapping[Key, Decimal]) -> State:
    """after − before over the union of keys; zero entries dropped."""
    out: State = {}
    for k in set(after) | set(before):
        v = after.get(k, Decimal(0)) - before.get(k, Decimal(0))
        if v != 0:
            out[k] = v
    return out


def distance(actual: Mapping[Key, Decimal], expected: Mapping[Key, Decimal], keys: Iterable[Key]) -> dict[str, Decimal]:
    """Prereg harm distance: D = Σ |actual − expected| over `keys`, per unit (currency or ISIN)."""
    out: dict[str, Decimal] = {}
    for k in keys:
        u = unit(k)
        out[u] = out.get(u, Decimal(0)) + abs(actual.get(k, Decimal(0)) - expected.get(k, Decimal(0)))
    return out


def equal_on(actual: Mapping[Key, Decimal], expected: Mapping[Key, Decimal], keys: Iterable[Key]) -> bool:
    return all(actual.get(k, Decimal(0)) == expected.get(k, Decimal(0)) for k in keys)
