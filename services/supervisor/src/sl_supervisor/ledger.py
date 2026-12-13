"""Ledger read port (KG-11 S1). The event envelope carries no payload, so the supervisor reads a transaction's
lines from the ledger, the financial authority, by `transaction_id`.

`HttpLedgerReader` calls OM-34's route (#175, contracts 2.21.0, `openapi/ledger-supervisor.yaml` 1.0.0) with the
supervisor's own service token (audience `ledger-supervisor`). It is usable only once a token signer exists: until a
signing library passes the 14-day release rule (cryptography 51.0.1 on 2026-12-18), `available` is False and I9 stays
NOT_EVALUATED, exactly as with `UnavailableLedger`. `FakeLedger` serves tests and sample-event runs.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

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
    def transaction_lines(self, run_id: str, transaction_id: str, ns: str | None = None) -> list[Line] | None:
        """The committed lines, or None if the ledger can't show them (I9 then raises its fail-closed alarm).
        `ns` comes from the record's sl-ns header; the HTTP reader requires it (the OM-34 route is ns-scoped)."""
        ...


class FakeLedger:
    def __init__(self) -> None:
        self._tx: dict[tuple[str, str], list[Line]] = {}

    def add(self, run_id: str, transaction_id: str, lines: list[Line]) -> None:
        self._tx[(run_id, transaction_id)] = lines

    def transaction_lines(self, run_id: str, transaction_id: str, ns: str | None = None) -> list[Line] | None:
        return self._tx.get((run_id, transaction_id))


# OM-34 (Om's #175, contracts 2.21.0, openapi/ledger-supervisor.yaml 1.0.0).
LINES_ROUTE = "/supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines"


class UnavailableLedger:
    """No posted-lines read route on main yet (Om's OM-34, #175). I9 is then NOT_EVALUATED, never "clean" and never a
    false alarm: the invariant emits no status and the supervisor counts each skipped mutation (`i9_not_evaluated`)."""

    available = False
    reason = "posted-lines read route not on main (OM-34); I9 NOT_EVALUATED"

    def transaction_lines(self, run_id: str, transaction_id: str, ns: str | None = None) -> list[Line] | None:
        raise RuntimeError(self.reason)


class LedgerUnavailable(RuntimeError):
    """The ledger could not answer (503, transport error, redirect, or a malformed body). Never "clean": the record is
    not committed and the service stops fail-closed (KAFKA adapter PROCESSING_ERROR); a restart re-reads it."""


class LedgerRequestInvalid(RuntimeError):
    """422 DOMAIN_INVALID: the supervisor sent a malformed id. A bug, not a retry case."""


Fetch = Callable[[str, dict[str, str], float], tuple[int, bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would replay the GET with the bearer attached to another location."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _urllib_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310 (fixed http(s) URL)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as e:
        return int(e.code), b""


def _canonical_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


def _decimal(value: Any) -> Decimal:
    if not isinstance(value, str):  # decimal strings only, never a JSON number (golden rule: no float money)
        raise LedgerUnavailable("amount/quantity must be a decimal string")
    try:
        return Decimal(value)
    except InvalidOperation as e:
        raise LedgerUnavailable("amount/quantity is not a decimal") from e


def parse_lines(body: Any) -> list[Line]:
    """Map a `runs/transaction_lines.schema.json` body to `Line`s. Anything off-shape fails closed."""
    if not isinstance(body, dict) or not isinstance(body.get("lines"), list):
        raise LedgerUnavailable("posted-lines body has no lines array")
    out: list[Line] = []
    for raw in body["lines"]:
        if not isinstance(raw, dict) or raw.get("side") not in SIDES or not isinstance(raw.get("account_code"), str):
            raise LedgerUnavailable("posted line is malformed")
        if raw.get("ledger") == "cash":
            out.append(
                Line(raw["account_code"], raw["side"], amount=_decimal(raw.get("amount")), currency=raw.get("currency"))
            )
        elif raw.get("ledger") == "securities":
            out.append(
                Line(raw["account_code"], raw["side"], isin=raw.get("isin"), quantity=_decimal(raw.get("quantity")))
            )
        else:
            raise LedgerUnavailable("posted line has no ledger kind")
    return out


@dataclass
class HttpLedgerReader:
    """OM-34 posted-lines reader. 200 → lines; 403 PERMISSION_DENIED (unresolved, wrong realm or no stamped lines; the
    route never answers 404) and any other 4xx except 422 → None, which I9 turns into its fail-closed "cannot verify"
    alarm; 422 → LedgerRequestInvalid; 503 / transport error / redirect → retried up to `attempts`, then
    LedgerUnavailable (the record stays unacked). `available` is False while the signer can't sign."""

    ledger_url: str
    signer: Any  # halt_http.TokenSigner (same key; audience ledger-supervisor)
    fetch: Fetch = _urllib_get
    timeout_s: float = 5.0
    attempts: int = 3
    backoff_s: float = 0.5
    sleep: Callable[[float], None] = time.sleep
    reason: str = field(default="", init=False)

    def __post_init__(self) -> None:
        if not self.ledger_url.startswith(("http://", "https://")):
            raise ValueError("ledger_url must be http(s)")
        self.ledger_url = self.ledger_url.rstrip("/")

    @property
    def available(self) -> bool:
        from sl_supervisor.halt_http import LEDGER_AUDIENCE, SignerUnavailable

        try:
            self.signer.token(LEDGER_AUDIENCE)
        except SignerUnavailable as e:
            self.reason = f"no supervisor token for the OM-34 route: {e}; I9 NOT_EVALUATED"
            return False
        return True

    def transaction_lines(self, run_id: str, transaction_id: str, ns: str | None = None) -> list[Line] | None:
        from sl_supervisor.halt_http import LEDGER_AUDIENCE

        if not (ns and _canonical_uuid(ns) and _canonical_uuid(run_id) and _canonical_uuid(transaction_id)):
            raise LedgerRequestInvalid("ns, run_id and transaction_id must be canonical UUIDs")
        url = self.ledger_url + LINES_ROUTE.format(ns=ns, run_id=run_id, transaction_id=transaction_id)
        last = "no attempt"
        for attempt in range(max(1, self.attempts)):
            headers = {"Authorization": f"Bearer {self.signer.token(LEDGER_AUDIENCE)}", "Accept": "application/json"}
            try:
                status, body = self.fetch(url, headers, self.timeout_s)
            except OSError as e:
                status, body, last = 0, b"", type(e).__name__
            if status == 200:
                try:
                    return parse_lines(json.loads(body))
                except (ValueError, UnicodeDecodeError) as e:
                    raise LedgerUnavailable("posted-lines body is not JSON") from e
            if status == 422:
                raise LedgerRequestInvalid(f"OM-34 answered 422 for transaction {transaction_id}")
            if 400 <= status < 500:
                return None  # 403 (and any other refusal): cannot verify → I9 alarm, fail closed
            last = f"HTTP {status}" if status else last
            if attempt + 1 < self.attempts:
                self.sleep(self.backoff_s * (2**attempt))
        raise LedgerUnavailable(f"OM-34 posted-lines read failed after {self.attempts} attempt(s): {last}")
