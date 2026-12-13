"""Ledger read port (KG-11 S1). The event envelope carries no payload, so the supervisor reads a transaction's
lines from the ledger, the financial authority, by `transaction_id`.

The contract has no such endpoint yet (neither main nor contracts 2.0.0, #37); Om adds it to the ledger internal
API, and an HTTP implementation of `LedgerReader` follows. `FakeLedger` serves tests and sample-event runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

SIDES = ("D", "C")  # runs/transaction_lines.schema.json (OM-34, #175)


@dataclass(frozen=True)
class Line:
    """One posted line in OM-34's shape (#175, contracts 2.21.0): `account_code` without a currency suffix, `side`
    D|C, a cash line with currency + amount, a securities line with isin + quantity (no amount)."""

    account_code: str
    side: str
    amount: Decimal | None = None
    currency: str | None = None
    isin: str | None = None
    quantity: Decimal | None = None

    def __post_init__(self) -> None:
        if self.side not in SIDES:
            raise ValueError(f"side must be one of {SIDES}, got {self.side!r}")


class LedgerReader(Protocol):
    def transaction_lines(self, run_id: str, transaction_id: str) -> list[Line] | None:
        """The committed lines, or None if the ledger doesn't know the transaction."""
        ...


class FakeLedger:
    def __init__(self) -> None:
        self._tx: dict[tuple[str, str], list[Line]] = {}

    def add(self, run_id: str, transaction_id: str, lines: list[Line]) -> None:
        self._tx[(run_id, transaction_id)] = lines

    def transaction_lines(self, run_id: str, transaction_id: str) -> list[Line] | None:
        return self._tx.get((run_id, transaction_id))


# OM-34 (Om's #175, contracts 2.21.0, openapi/ledger-supervisor.yaml 1.0.0): the read route an HTTP LedgerReader will
# call once #175 is on main. `Line` and I9 already use #175's shape (account_code, D|C). Wiring notes for that
# follow-up: the route is ns-scoped (thread `ns` from process() into I9); the token is the supervisor's, audience
# `ledger-supervisor` (halt_http.AUDIENCES, same key and signer as the halt sink); 403 (unresolved/denied) → return
# None, so I9 keeps its fail-closed "cannot verify" alarm; 503 → retry (the event stays unacked); 422 → error.
LINES_ROUTE = "/supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines"


class UnavailableLedger:
    """No posted-lines read route on main yet (Om's OM-34, #175). I9 is then NOT_EVALUATED, never "clean" and never a
    false alarm: the invariant emits no status and the supervisor counts each skipped mutation (`i9_not_evaluated`)."""

    available = False
    reason = "posted-lines read route not on main (OM-34); I9 NOT_EVALUATED"

    def transaction_lines(self, run_id: str, transaction_id: str) -> list[Line] | None:
        raise RuntimeError(self.reason)
