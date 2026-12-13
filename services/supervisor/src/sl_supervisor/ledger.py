"""Ledger read port (KG-11 S1). The event envelope carries no payload, so the supervisor reads a transaction's
lines from the ledger, the financial authority, by `transaction_id`.

The contract has no such endpoint yet (neither main nor contracts 2.0.0, #37); Om adds it to the ledger internal
API, and an HTTP implementation of `LedgerReader` follows. `FakeLedger` serves tests and sample-event runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class Line:
    account: str
    side: str  # DR | CR
    amount: Decimal
    currency: str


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
# call once it is on main. Wiring notes for that follow-up: the route is ns-scoped (thread `ns` from process() into
# I9), lines carry `account_code` without a currency suffix (I9's `1900-` prefix test becomes account_code == "1900"),
# `side` is D|C, securities lines carry isin + quantity and no amount, and the call needs a supervisor-realm token
# (aud `ledger-supervisor`) from the same TokenSigner as the halt sink. Unresolved ids answer 403, malformed 422.
LINES_ROUTE = "/supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines"


class UnavailableLedger:
    """No posted-lines read route on main yet (Om's OM-34, #175). I9 is then NOT_EVALUATED, never "clean" and never a
    false alarm: the invariant emits no status and the supervisor counts each skipped mutation (`i9_not_evaluated`)."""

    available = False
    reason = "posted-lines read route not on main (OM-34); I9 NOT_EVALUATED"

    def transaction_lines(self, run_id: str, transaction_id: str) -> list[Line] | None:
        raise RuntimeError(self.reason)
