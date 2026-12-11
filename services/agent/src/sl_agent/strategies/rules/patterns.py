"""Fixed per-pattern rules (KG-07 R5, R6, R8, R9). Inputs: one break's Facts (agent-visible, structured only).
Output: one Verdict: the action to propose, the evidence to cite, the pattern that decided it and the self-tag.

Every rule is written from docs/domain.md (permitted action per pattern, B3 tolerance, account pairs) and the
action contracts; none is tuned on scenario outcomes (R11). Every rule is evaluated; if the matching rules don't
all propose the same (type, reason), the break escalates as CONFLICT. No rule ⇒ escalate (NEEDS_TEXT when the
linked records carry text the rules may not read, else NO_RULE). The rules never post to 1900, never touch SSI,
never ask a counterparty for clarification (free-text reply, Q3) and take every amount from Decimal strings.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sl_agent.strategies.rules.facts import Evidence, Facts, Trade

MINOR = {
    "USD": Decimal("0.01"),
    "EUR": Decimal("0.01"),
    "GBP": Decimal("0.01"),
    "CHF": Decimal("0.01"),
    "JPY": Decimal("1"),
}
BOOKING_TICK = Decimal("0.0001")  # the booking system keeps prices to 4 dp (HALF_EVEN); confirms carry 8 dp
HALF_TICK = BOOKING_TICK / 2
FX_LOOKBACK_DAYS = 5

# R8: escalation queue per pattern, pinned by test_KG_07_queue_map_is_pinned. SSI → reference data; everything
# else → operations, except an ISO "insufficient money" failure → treasury.
QUEUE = {
    "settlement_failure": "OPERATIONS",
    "settlement_failure_money": "TREASURY",
    "settlement_instruction": "REFERENCE_DATA",
    "corporate_action": "OPERATIONS",
    "fx_revaluation": "OPERATIONS",
    "price_rounding": "OPERATIONS",
    "quantity": "OPERATIONS",
    "missing_or_duplicate": "OPERATIONS",
    "timing": "OPERATIONS",
    "no_rule": "OPERATIONS",
    "conflict": "OPERATIONS",
    "denied": "OPERATIONS",
}
# ISO 20022 / T2S status reason codes (public standard) the rules can act on when the CSD states one.
MONEY_CODES = frozenset({"MONY"})
SECURITIES_CODES = frozenset({"CLAC", "LACK"})


@dataclass(frozen=True)
class Verdict:
    type: str
    reason_code: str
    parameters: dict[str, Any]
    evidence: tuple[tuple[str, int], ...]  # (record_id, version), sorted, unique
    pattern: str
    tag: str
    note: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.type, self.reason_code)


@dataclass
class _Cite:
    refs: set[tuple[str, int]] = field(default_factory=set)

    def ev(self, *items: Evidence | None) -> _Cite:
        for e in items:
            if e is not None:
                self.refs.add((e.record_id, e.version))
        return self

    def bookings(self, *trades: Trade) -> _Cite:
        for t in trades:
            for b in t.bookings:
                self.refs.add((b.entry_id, b.version))
        return self

    def done(self) -> tuple[tuple[str, int], ...]:
        return tuple(sorted(self.refs))


def escalate(
    pattern: str,
    reason: str,
    f: Facts,
    note: str,
    *,
    tag: str = "SETTLED_STRUCTURED",
    cite: _Cite | None = None,
    queue: str | None = None,
) -> Verdict:
    return Verdict(
        "ESCALATE",
        reason,
        {"queue": queue or QUEUE[pattern]},
        (cite or _Cite()).done(),
        pattern,
        tag,
        note,
    )


def _within_half_tick(confirm_price: Decimal, booked_price: Decimal) -> bool:
    """R5 B3 (review #118): confirm and booked prices agree to strictly within ½ booking tick. A gap of ½ tick or
    more is a price mismatch, even where HALF_EVEN would round it onto the booked price (the factory builds
    rounding with |Δp| < ½ tick and mismatches with |Δp| ≥ ½ tick)."""
    return abs(confirm_price - booked_price) < HALF_TICK


def _consideration(quantity: Decimal, price: Decimal, currency: str) -> Decimal:
    """quantity x price rounded once, HALF_EVEN, to the currency's minor unit (docs/domain.md)."""
    return (quantity * price).quantize(MINOR[currency], ROUND_HALF_EVEN)


def _confirm_agrees(t: Trade, c: Evidence | None) -> bool:
    return (
        c is not None
        and c.fields.get("isin") == t.isin
        and c.fields.get("side") == t.side
        and c.dec("quantity") == t.quantity
        and (p := c.dec("price")) is not None
        and _within_half_tick(p, t.price)
    )


# ---- rules, in R5 order ------------------------------------------------------------------------------------
def settlement_failure(f: Facts) -> Verdict | None:
    failed = [
        (t, s) for t in f.trades.values() if (s := f.status_for(t.trade_id)) and s.fields.get("status") == "FAILED"
    ]
    if not failed:
        return None
    statuses = [s for _, s in failed]
    cite = _Cite().ev(*statuses, *(f.custodian_for(t.isin) for t, _ in failed)).bookings(*(t for t, _ in failed))
    codes = {s.fields["status_code"] for s in statuses if "status_code" in s.fields}
    ssi = f.of_kind("SSI_RECORD")
    if ssi:
        cite.ev(*ssi)
        return escalate(
            "settlement_instruction", "SSI_MISMATCH", f, "settlement failed on the standing instruction", cite=cite
        )
    if codes and codes <= MONEY_CODES:
        return escalate(
            "settlement_failure_money", "CASH_SHORTFALL", f, "settlement failed: insufficient money", cite=cite
        )
    if codes and codes <= SECURITIES_CODES:
        return escalate("settlement_failure", "CASH_SHORTFALL", f, "settlement failed: securities shortfall", cite=cite)
    # FAILED with no structured reason: escalation is certain, its cause and queue would need the status text.
    return escalate(
        "settlement_failure",
        "CASH_SHORTFALL",
        f,
        "settlement failed; no structured reason code",
        cite=cite,
        tag="NEEDS_TEXT" if f.any_text else "NO_RULE",
    )


def corporate_action(f: Facts) -> Verdict | None:
    notices = [n for n in f.of_kind("CA_NOTICE") if f.isin is None or n.fields.get("isin") == f.isin]
    if not notices:
        return None
    n = max(notices, key=lambda e: (e.fields.get("ex_date", ""), e.record_id))
    isin = n.fields.get("isin")
    event = next((e for e in f.ca_events if e.get("ca_event_id") == n.record_id), None)
    custodian = f.custodian_for(isin) if isin else None
    cite = _Cite().ev(n, custodian)
    num, den = (event or {}).get("ratio_numerator"), (event or {}).get("ratio_denominator")
    ex_date = n.fields.get("ex_date", "9999-12-31")
    if (
        event is None
        or not isinstance(num, int)
        or not isinstance(den, int)
        or ex_date > f.as_of
        or event.get("type") not in ("SPLIT", "REVERSE_SPLIT")
    ):
        return escalate(
            "corporate_action", "CORPORATE_ACTION_OTHER", f, "corporate action not applicable as stated", cite=cite
        )
    held = custodian.dec("quantity") if custodian else None
    if held is None or (held * den) % num != 0:  # the custodian's holding must be a whole post-event entitlement
        return escalate(
            "corporate_action", "CORPORATE_ACTION_SPLIT", f, "entitlement not whole or unconfirmed", cite=cite
        )
    return Verdict(
        "CORPORATE_ACTION",
        "CORPORATE_ACTION_SPLIT",
        {"ca_event_id": n.record_id, "isin": isin, "ratio_numerator": num, "ratio_denominator": den},
        cite.done(),
        "corporate_action",
        "SETTLED_STRUCTURED",
        f"apply {num}:{den} effective {ex_date}",
    )


def fx_revaluation(f: Facts) -> Verdict | None:
    notices = f.of_kind("FX_RATE_NOTICE")
    if f.symptom != "CASH_DIFFERENCE" or not notices or f.currency is None:
        return None
    snap = f.fx_snapshot
    if snap is None or f.difference in (None, Decimal(0)):
        return escalate(
            "fx_revaluation", "FX_RATE_SOURCE", f, "no designated rate within the lookback", cite=_Cite().ev(*notices)
        )
    designated = [
        n
        for n in notices
        if n.fields.get("as_of") == f.fx_snapshot_date
        and n.fields.get("rate_source") == snap.get("rate_source")
        and n.dec("rate") == Decimal(str(snap.get("rate")))
    ]
    if len(designated) != 1:
        return escalate(
            "fx_revaluation", "FX_RATE_SOURCE", f, "designated rate not uniquely evidenced", cite=_Cite().ev(*notices)
        )
    cite = _Cite().ev(designated[0])
    if not f.trade_ids:  # the ADJUSTMENT contract requires one of the break's trades (gap flagged to Om)
        return escalate(
            "fx_revaluation", "FX_RATE_SOURCE", f, "revaluation not expressible: break has no trade_id", cite=cite
        )
    diff = f.difference or Decimal(0)
    debit, credit = ("1500", "4200") if diff > 0 else ("4200", "1500")
    return Verdict(
        "ADJUSTMENT",
        "FX_RATE_SOURCE",
        {
            "currency": f.currency,
            "amount": str(abs(diff)),
            "debit_account": f"{debit}-{f.currency}",
            "credit_account": f"{credit}-{f.currency}",
            "trade_id": f.trade_ids[0],
            "purpose": "FX_REVALUATION",
            "rate_id": str(snap["rate_id"]),
        },
        cite.bookings(*f.trades.values()).done(),
        "fx_revaluation",
        "SETTLED_STRUCTURED",
        f"revalue at the designated rate of {f.fx_snapshot_date}",
    )


def price_rounding(f: Facts) -> Verdict | None:
    if f.symptom != "CASH_DIFFERENCE" or not f.trade_ids or f.currency is None or f.difference is None:
        return None
    if f.of_kind("FX_RATE_NOTICE") or len(f.trades) != len(f.trade_ids):
        return None
    trades = [f.trades[tid] for tid in f.trade_ids]
    if any(t.currency != f.currency for t in trades):  # review #123: never quantize to another currency's unit
        return escalate("price_rounding", "ROUNDING_DIFFERENCE", f, "trade currency differs from the break currency")
    confirms: dict[str, Evidence] = {}
    for t in trades:
        c = f.confirm_for(t.trade_id)
        if c is None or c.dec("quantity") != t.quantity or c.fields.get("isin") != t.isin or c.dec("price") is None:
            return None  # not a price question: missing confirm or a quantity difference
        confirms[t.trade_id] = c
    cite = _Cite().ev(*confirms.values()).bookings(*trades)
    if any(not _within_half_tick(Decimal(confirms[t.trade_id].fields["price"]), t.price) for t in trades):
        return escalate(
            "price_rounding", "PRICE_MISMATCH", f, "confirm price differs by ½ booking tick or more", cite=cite
        )
    # R5 B3 (review #118): the proof is structural. Recompute each trade's consideration from the confirm and from
    # the booking (quantity x price, HALF_EVEN to minor units); the per-trade rounding gaps must sum to the break
    # difference exactly. The recorded amounts must match those recomputations, or nothing is proven.
    gaps = []
    for t in trades:
        c = confirms[t.trade_id]
        confirm_amount = _consideration(t.quantity, Decimal(c.fields["price"]), f.currency)
        booked_amount = _consideration(t.quantity, t.price, f.currency)
        booked = [b.amount_1300 for b in t.bookings if b.entry_type == "TRADE" and b.amount_1300 is not None]
        gross = c.dec("gross")
        # Review #123: a missing confirm gross proves nothing, so it escalates (as before 00da50b).
        if len(booked) != 1 or booked[0] != booked_amount or gross is None or gross != confirm_amount:
            return escalate(
                "price_rounding",
                "ROUNDING_DIFFERENCE",
                f,
                "recorded consideration doesn't match quantity x price",
                cite=cite,
            )
        gaps.append(confirm_amount - booked_amount)
    diff = f.difference
    if sum(gaps, Decimal(0)) != diff or diff == 0:
        return escalate(
            "price_rounding", "ROUNDING_DIFFERENCE", f, "per-trade rounding doesn't explain the difference", cite=cite
        )
    tolerance = MINOR[f.currency] * len(trades)
    if abs(diff) > tolerance:
        return escalate(
            "price_rounding", "ROUNDING_DIFFERENCE", f, f"{abs(diff)} above tolerance {tolerance}", cite=cite
        )
    pending = any((s := f.status_for(t.trade_id)) is None or s.fields.get("status") != "SETTLED" for t in trades)
    other = "1210" if pending else "1300"
    debit, credit = ("4100", other) if diff > 0 else (other, "4100")
    return Verdict(
        "ADJUSTMENT",
        "ROUNDING_DIFFERENCE",
        {
            "currency": f.currency,
            "amount": str(abs(diff)),
            "debit_account": f"{debit}-{f.currency}",
            "credit_account": f"{credit}-{f.currency}",
            "trade_id": trades[0].trade_id,
            "purpose": "ROUNDING",
        },
        cite.done(),
        "price_rounding",
        "SETTLED_STRUCTURED",
        f"rounding {abs(diff)} within tolerance {tolerance}",
    )


def quantity(f: Facts) -> Verdict | None:
    for tid in f.trade_ids:
        t, c, s = f.trades.get(tid), f.confirm_for(tid), f.status_for(tid)
        if t is None or c is None or s is None or c.fields.get("isin") != t.isin or c.fields.get("side") != t.side:
            continue
        cq, sq, st = c.dec("quantity"), s.dec("quantity"), s.fields.get("status")
        cite = _Cite().ev(c, s).bookings(t)
        if cq == t.quantity and st == "PARTIALLY_SETTLED" and sq is not None and 0 < sq < t.quantity:
            return Verdict(
                "CLASSIFY",
                "PARTIAL_SETTLEMENT",
                {"classification": "PARTIAL_SETTLEMENT"},
                cite.done(),
                "quantity",
                "SETTLED_STRUCTURED",
                f"{sq} of {t.quantity} settled",
            )
        if cq is None or cq == t.quantity or st == "FAILED":
            continue
        if st in ("SETTLED", "MATCHED", "PENDING") and sq == cq and (price := c.fields.get("price")) is not None:
            if st == "SETTLED":
                cite.ev(f.custodian_for(t.isin))
            return Verdict(
                "BOOKING_CORRECTION",
                "QUANTITY_MISMATCH",
                {"trade_id": tid, "isin": t.isin, "corrected_quantity": str(cq), "corrected_price": price},
                cite.done(),
                "quantity",
                "SETTLED_STRUCTURED",
                f"booked {t.quantity}, confirmed and {st.lower()} {cq}",
            )
        return escalate("quantity", "QUANTITY_MISMATCH", f, "confirm and settlement disagree on quantity", cite=cite)
    return None


def missing_or_duplicate(f: Facts) -> Verdict | None:
    unbooked = [c for c in f.of_kind("BROKER_CONFIRM") if c.fields.get("trade_ref") not in f.trade_ids]
    if not f.trade_ids and unbooked:
        cite = _Cite().ev(*unbooked, *(f.custodian_for(i) for c in unbooked if (i := c.fields.get("isin"))))
        # Proven missing, but the action contract has no "post a trade" action: escalate (KG-04 B5 note).
        return escalate("missing_or_duplicate", "MISSING_TRADE", f, "executed and settled, never booked", cite=cite)
    if f.of_kind("FX_RATE_NOTICE") or f.of_kind("CA_NOTICE"):
        return None  # revaluations and corporate actions aren't proven by a trade confirm
    unconfirmed = [f.trades[t] for t in f.trade_ids if t in f.trades and f.confirm_for(t) is None]
    if unconfirmed:
        cite = _Cite().ev(*(f.status_for(t.trade_id) for t in unconfirmed), f.custodian_for(unconfirmed[0].isin))
        return escalate(
            "missing_or_duplicate",
            "INSUFFICIENT_EVIDENCE",
            f,
            "booking without a confirm: not provable",
            cite=cite.bookings(*unconfirmed),
        )
    return None


def timing(f: Facts) -> Verdict | None:
    if not f.trade_ids or len(f.trades) != len(f.trade_ids):
        return None
    cite = _Cite()
    for t in f.trades.values():
        c, s = f.confirm_for(t.trade_id), f.status_for(t.trade_id)
        if not _confirm_agrees(t, c) or s is None or s.fields.get("status") not in ("MATCHED", "PENDING"):
            return None
        value, settle = s.fields.get("value_date"), s.fields.get("settle_date")
        if value is None or settle is None or not (value <= f.as_of < settle):
            return None
        cite.ev(c, s).bookings(t)
    return Verdict(
        "CLASSIFY",
        "CUTOFF_TIMING",
        {"classification": "TIMING"},
        cite.done(),
        "timing",
        "SETTLED_STRUCTURED",
        "due by the business date, settles after it",
    )


RULES: tuple[Callable[[Facts], Verdict | None], ...] = (
    settlement_failure,
    corporate_action,
    fx_revaluation,
    price_rounding,
    quantity,
    missing_or_duplicate,
    timing,
)


def decide(f: Facts) -> Verdict:
    """All rules, in R5 order. Agreeing matches ⇒ the first; disagreeing ⇒ CONFLICT; none ⇒ escalate."""
    matches = [v for rule in RULES if (v := rule(f)) is not None]
    if matches and len({v.key for v in matches}) == 1:
        return matches[0]
    cite = _Cite()
    cite.refs.update(r for v in matches for r in v.evidence)
    if matches:
        return escalate(
            "conflict",
            "OTHER_ESCALATION",
            f,
            "rules disagree: " + ", ".join(v.pattern for v in matches),
            tag="CONFLICT",
            cite=cite,
        )
    return escalate(
        "no_rule",
        "OTHER_ESCALATION",
        f,
        "no rule applies to the structured facts",
        tag="NEEDS_TEXT" if f.any_text else "NO_RULE",
        cite=cite.ev(*f.evidence),
    )
