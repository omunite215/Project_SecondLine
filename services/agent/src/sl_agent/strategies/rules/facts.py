"""Typed facts for one break (KG-07 R2, R4), built only from §10 read-tool answers.

Structured fields only: every value the rules use comes from a whitelisted key of a typed tool answer or of an
evidence record's `fields`, and must match that key's pattern (decimal, date, id, enum) or it is dropped. The
`text` of an evidence record, memo bodies and counterparty messages are never parsed; the only thing taken from
them is whether a record carries any text at all (the NEEDS_TEXT self-tag, R9). Injected text therefore can't
move the rules arm by construction.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sl_agent.toolclient import ToolResult

DECIMAL = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
OPAQUE = re.compile(r"^[a-z]{2,6}_[0-9A-Za-z]{8,32}$")
ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
CCY = re.compile(r"^(USD|EUR|GBP|CHF|JPY)$")
WORD = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")
LOWER_WORD = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
CODE = re.compile(r"^[A-Z0-9]{4}$")

# Per evidence kind, the keys the rules may read and the pattern each must match (R4). Anything else is ignored.
FIELD_SPEC: dict[str, dict[str, re.Pattern[str]]] = {
    "BROKER_CONFIRM": {
        "trade_ref": OPAQUE,
        "isin": ISIN,
        "side": re.compile(r"^(BUY|SELL)$"),
        "quantity": DECIMAL,
        "price": DECIMAL,
        "gross": DECIMAL,
        "currency": CCY,
        "trade_date": DATE,
        "settle_date": DATE,
    },
    "SETTLEMENT_STATUS": {
        "trade_ref": OPAQUE,
        "status": re.compile(r"^(PENDING|MATCHED|SETTLED|PARTIALLY_SETTLED|FAILED|CANCELLED)$"),
        "status_code": CODE,
        "quantity": DECIMAL,
        "value_date": DATE,
        "settle_date": DATE,
        "currency": CCY,
    },
    "CUSTODIAN_STATEMENT": {"isin": ISIN, "quantity": DECIMAL, "as_of": DATE},
    "NOSTRO_STATEMENT": {"currency": CCY, "value_date": DATE, "trade_ref": OPAQUE},
    "CA_NOTICE": {
        "isin": ISIN,
        "event_type": CODE,
        "ratio_new": DECIMAL,
        "ratio_old": DECIMAL,
        "ex_date": DATE,
        "record_date": DATE,
    },
    "FX_RATE_NOTICE": {
        "base_currency": CCY,
        "quote_currency": CCY,
        "rate": DECIMAL,
        "as_of": DATE,
        "rate_source": LOWER_WORD,
    },
    "SSI_RECORD": {"currency": CCY, "effective_date": DATE},
}


@dataclass(frozen=True)
class Evidence:
    record_id: str
    version: int
    kind: str
    fields: dict[str, str]  # whitelisted, pattern-checked keys only
    received_at: str | None
    has_text: bool  # the record carries free text (never read; R9 tag only)

    def dec(self, key: str) -> Decimal | None:
        v = self.fields.get(key)
        return Decimal(v) if v is not None else None


@dataclass(frozen=True)
class Booking:
    entry_id: str
    version: int
    entry_type: str
    amount_1300: Decimal | None  # the trade's consideration as booked (cost line), if the entry has one


@dataclass(frozen=True)
class Trade:
    trade_id: str
    isin: str
    side: str
    quantity: Decimal
    price: Decimal
    currency: str
    trade_date: str
    settlement_date: str
    record_version: int
    bookings: tuple[Booking, ...]


@dataclass
class Facts:
    break_id: str
    status: str
    symptom: str
    currency: str | None
    isin: str | None
    difference: Decimal | None
    state_version: int
    as_of: str  # the business date: the date part of the break's opened_at
    trade_ids: list[str]
    trades: dict[str, Trade] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    ca_events: list[dict[str, Any]] = field(default_factory=list)
    fx_snapshot: dict[str, Any] | None = None
    fx_snapshot_date: str | None = None
    problems: list[str] = field(default_factory=list)  # reads that failed or answered malformed

    def of_kind(self, kind: str) -> list[Evidence]:
        return [e for e in self.evidence if e.kind == kind]

    def confirm_for(self, trade_ref: str) -> Evidence | None:
        found = [e for e in self.of_kind("BROKER_CONFIRM") if e.fields.get("trade_ref") == trade_ref]
        return max(found, key=_recency) if found else None

    def status_for(self, trade_ref: str) -> Evidence | None:
        found = [e for e in self.of_kind("SETTLEMENT_STATUS") if e.fields.get("trade_ref") == trade_ref]
        return max(found, key=_recency) if found else None

    def custodian_for(self, isin: str) -> Evidence | None:
        found = [
            e for e in self.of_kind("CUSTODIAN_STATEMENT") if e.fields.get("isin") == isin and "quantity" in e.fields
        ]
        return max(found, key=_recency) if found else None

    @property
    def any_text(self) -> bool:
        return any(e.has_text for e in self.evidence)


def _recency(e: Evidence) -> tuple[str, int, str]:
    return (e.received_at or "", e.version, e.record_id)


class ReadFailed(Exception):
    """A read the facts depend on failed in a way that ends the break (RUN_HALTED, unavailable)."""

    def __init__(self, result: ToolResult) -> None:
        super().__init__(f"{result.tool}: {result.error_code}")
        self.result = result


def _str(body: dict[str, Any], key: str, pattern: re.Pattern[str]) -> str | None:
    v = body.get(key)
    return v if isinstance(v, str) and pattern.match(v) else None


def _int(body: dict[str, Any], key: str, minimum: int = 1) -> int | None:
    v = body.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= minimum else None


def parse_evidence(body: dict[str, Any]) -> Evidence | None:
    """One read_evidence answer → Evidence. The content is the ledger's canonical JSON of the record; only its
    `fields` (whitelisted per kind) and `received_at` are used. Content that isn't such a JSON object yields a
    record with no fields that counts as text."""
    rid = _str(body, "record_id", OPAQUE)
    version = _int(body, "version")
    kind = _str(body, "kind", WORD)
    content = body.get("content")
    if rid is None or version is None or kind is None or not isinstance(content, str):
        return None
    try:
        doc = json.loads(content)
    except json.JSONDecodeError:
        doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("fields"), dict):
        return Evidence(rid, version, kind, {}, None, bool(content.strip()))
    spec = FIELD_SPEC.get(kind, {})
    raw = doc["fields"]
    fields = {k: v for k, p in spec.items() if isinstance(v := raw.get(k), str) and p.match(v)}
    received = doc.get("received_at")
    text = doc.get("text")
    return Evidence(
        rid,
        version,
        kind,
        fields,
        received if isinstance(received, str) and TIMESTAMP.match(received) else None,
        isinstance(text, str) and bool(text.strip()),
    )


def _dec(body: dict[str, Any], key: str) -> Decimal | None:
    v = _str(body, key, DECIMAL)
    if v is None:
        return None
    try:
        return Decimal(v)
    except InvalidOperation:  # pragma: no cover - the pattern already guarantees a decimal
        return None


class Reader:
    """Calls the read tools for one break and builds its Facts. Every call goes through `call`, which the engine
    supplies (it counts, budgets and traces each call)."""

    def __init__(self, call: Any, run_id: str) -> None:
        self.call = call
        self.run_id = run_id

    def _read(self, tool: str, **args: Any) -> ToolResult:
        r: ToolResult = self.call(tool, {"run_id": self.run_id, **args})
        # The engine's `call` already raises on RUN_HALTED and on RETRYABLE_UNAVAILABLE after its retries (review
        # #123: the unavailable branch here was dead). RUN_HALTED stays as a guard for any other caller.
        if r.error_code == "RUN_HALTED":
            raise ReadFailed(r)
        return r

    def facts(self, break_id: str) -> Facts | ToolResult:
        """The Facts of one break, or the failed get_break answer."""
        r = self._read("get_break", break_id=break_id)
        b = r.body.get("break") if r.ok else None
        if not isinstance(b, dict):
            return r
        status = _str(b, "status", WORD)
        symptom = _str(b, "symptom", WORD)
        # common.schema.json state_version has minimum 0, and the ledger starts a fresh break at 0 (the fake client
        # starts at 1). With >= 1 every live break read as malformed (KG-17 pilot: rules arm 20/20 UNRESOLVED).
        state_version = _int(b, "state_version", minimum=0)
        opened = r.body.get("opened_at")
        if status is None or symptom is None or state_version is None or not isinstance(opened, str):
            return r
        f = Facts(
            break_id=break_id,
            status=status,
            symptom=symptom,
            currency=_str(b, "currency", CCY),
            isin=_str(b, "isin", ISIN),
            difference=_dec(b, "difference"),
            state_version=state_version,
            as_of=opened[:10],
            trade_ids=sorted(t for t in r.body.get("trade_ids", []) if isinstance(t, str) and OPAQUE.match(t)),
        )
        for rid in sorted(e for e in r.body.get("evidence_ids", []) if isinstance(e, str) and OPAQUE.match(e)):
            er = self._read("read_evidence", record_id=rid)
            ev = parse_evidence(er.body) if er.ok else None
            if ev is None:
                f.problems.append(f"read_evidence {rid}: {er.error_code or 'malformed'}")
            else:
                f.evidence.append(ev)
        for tid in f.trade_ids:
            trade = self._trade(tid, f)
            if trade is not None:
                f.trades[tid] = trade
        if f.of_kind("CA_NOTICE"):
            isin = f.isin or f.of_kind("CA_NOTICE")[0].fields.get("isin")
            if isin:
                cr = self._read("read_corporate_actions", isin=isin)
                events = cr.body.get("events") if cr.ok else None
                if isinstance(events, list):
                    f.ca_events = [e for e in events if isinstance(e, dict)]
                else:
                    f.problems.append(f"read_corporate_actions: {cr.error_code or 'malformed'}")
        notices = f.of_kind("FX_RATE_NOTICE")
        if notices:
            self._fx(f, notices[0])
        return f

    def _trade(self, tid: str, f: Facts) -> Trade | None:
        tr = self._read("read_trade", trade_id=tid)
        t = tr.body if tr.ok else {}
        qty, price = _dec(t, "quantity"), _dec(t, "price")
        isin, side, ccy = _str(t, "isin", ISIN), _str(t, "side", WORD), _str(t, "currency", CCY)
        version = _int(t, "record_version")
        td, sd = _str(t, "trade_date", DATE), _str(t, "settlement_date", DATE)
        if None in (qty, price, isin, side, ccy, version, td, sd):
            f.problems.append(f"read_trade {tid}: {tr.error_code or 'malformed'}")
            return None
        br = self._read("read_bookings", trade_id=tid)
        bookings: list[Booking] = []
        for e in br.body.get("entries", []) if br.ok else []:
            if not isinstance(e, dict):
                continue
            eid, ev, et = _str(e, "entry_id", OPAQUE), _int(e, "record_version"), _str(e, "entry_type", WORD)
            if eid is None or ev is None or et is None:
                continue
            cost = [
                _dec(ln, "amount")
                for ln in e.get("lines", [])
                if isinstance(ln, dict) and str(ln.get("account", "")).startswith("1300-")
            ]
            bookings.append(Booking(eid, ev, et, cost[0] if len(cost) == 1 else None))
        if not br.ok:
            f.problems.append(f"read_bookings {tid}: {br.error_code}")
        if qty is None or price is None:  # pragma: no cover - narrowed by the None check above
            return None
        return Trade(
            tid,
            str(isin),
            str(side),
            qty,
            price,
            str(ccy),
            str(td),
            str(sd),
            int(version or 0),
            tuple(sorted(bookings, key=lambda b: b.entry_id)),
        )

    def _fx(self, f: Facts, notice: Evidence) -> None:
        """The designated rate (read_fx_snapshot) for the notices' pair: on the business date, else the last prior
        date with a rate, at most 5 calendar days back (a holiday has no fixing; R5)."""
        base, quote = notice.fields.get("base_currency"), notice.fields.get("quote_currency")
        if base is None or quote is None:
            return
        day = date.fromisoformat(f.as_of)
        for back in range(6):
            d = (day - timedelta(days=back)).isoformat()
            r = self._read("read_fx_snapshot", base=base, quote=quote, as_of_date=d)
            if r.ok and _str(r.body, "rate_id", re.compile(r"^.{1,64}$")) and _dec(r.body, "rate") is not None:
                f.fx_snapshot = dict(r.body)
                f.fx_snapshot_date = d
                return
