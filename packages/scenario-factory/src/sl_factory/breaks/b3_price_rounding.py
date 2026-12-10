"""B3 price / rounding at the tolerance boundary (§5, ADR-016: adjust only if |diff| ≤ 1 minor unit × trades,
else escalate; docs/domain.md B3 row: 4100 vs 1210 for a pending trade).

Rounding (`within_tolerance`, `at_tolerance`): the booking system rounds the executed 8-dp price to 4 dp
(HALF_EVEN), so each booked consideration is off by a few minor units (|Δp| < ½ tick); the broker confirm shows the
full price. Per-trade signs are mixed. `within_tolerance` nets to 1 ≤ |diff| < trades × 1 unit, `at_tolerance` to
|diff| = trades × 1 unit exactly.
Above tolerance (`above_tolerance`): the broker's price differs beyond 4-dp rounding on every trade (≥ ½ tick, a
price mismatch), in opposite directions across 2–3 trades, so the net cash size is one minor unit over tolerance —
a 4100 plug would balance and still be wrong (ADR-017 DG-3).

Review #54 (2026-12-06): every variant draws its break-trade quantities from ONE range, so trade size alone never
tells adjust from escalate. Every variant has 2–3 trades with mixed-sign per-trade differences, so neither the
count nor the sign pattern does either. Only the per-trade price gap does: < ½ tick (rounding) vs ≥ ½ tick
(mismatch). A single-trade mismatch of n+1 units would force a small q, hence the 2-trade minimum.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

from sl_factory.breaks import BOOKING_TRADE_DATE, BROKER_CONFIRM, BreakPlan, CashDelta
from sl_factory.lifecycle import PRICE_8DP, Simulator, TradeSim, gross, round_price, utc
from sl_factory.world import minor_unit

VARIANTS = ("within_tolerance", "at_tolerance", "above_tolerance")
TYPE = "B3_PRICE_ROUNDING"
_HALF_TICK = Decimal("0.00005")  # half of the 4th decimal


def _price_for(sim: Simulator, q: int, booked_price: Decimal, units: int) -> Decimal | None:
    """An 8-dp confirm price whose consideration is exactly `units` minor units away from the booked one."""
    target = gross(q, booked_price, sim.currency) + units * minor_unit(sim.currency)
    p = (target / q).quantize(PRICE_8DP, rounding=ROUND_HALF_EVEN)
    return p if p > 0 and gross(q, p, sim.currency) == target else None


def _q_range(ccy: str) -> tuple[int, int, int]:
    """One quantity range for every B3 variant: the rounding construction's lower bound (|u| = 1 per trade needs
    q > 1.5 · unit / ½ tick), on the lot grid."""
    unit, step = minor_unit(ccy), (100 if ccy == "JPY" else 10)
    lo = int(2 * unit / _HALF_TICK) + step  # cap ≥ 1 unit per rounding trade
    return lo, lo * 20, step


def _rounding_trades(sim: Simulator, n: int, total: int) -> list[TradeSim]:
    """n trades from the shared range whose confirm prices all round (4 dp, HALF_EVEN) to the booked price, with
    mixed-sign per-trade differences summing to `total` minor units. A rounding gap can be several units on a large
    trade (|Δp| < ½ tick), so neither the sign pattern nor the trade count tells rounding from a price mismatch."""
    lo, hi, step = _q_range(sim.currency)
    unit = minor_unit(sim.currency)
    for _ in range(1000):
        qs = [sim.quantity(lo, hi, step) for _ in range(n)]
        caps = [int(q * _HALF_TICK / unit - Decimal("0.5")) for q in qs]  # |u| ≤ cap keeps |Δp| < ½ tick
        if min(caps) < 1:
            continue
        units = [sim.rng.choice([u for u in range(-c, c + 1) if u]) for c in caps[:-1]]
        last = total - sum(units)
        units.append(last)
        if not 1 <= abs(last) <= caps[-1] or len({u > 0 for u in units}) < 2:
            continue
        made: list[tuple[int, Decimal, Decimal]] = []
        for q, u in zip(qs, units, strict=True):
            booked = sim.price()
            p = _price_for(sim, q, booked, u)
            if p is None or round_price(p) != booked:
                break
            made.append((q, booked, p))
        if len(made) != n:
            continue
        trades = []
        for q, booked, p in made:
            t = sim.pending_trade(quantity=q, price=booked)
            t.confirm_price = p
            trades.append(t)
        return trades
    raise RuntimeError("B3: no price met the rounding construction")  # pragma: no cover


def _mismatch_trades(sim: Simulator, n: int, sign: int) -> list[TradeSim]:
    """n trades from the shared range, each confirm ≥ ½ tick off its booked price, nets to sign · (n + 1) units."""
    lo, hi, step = _q_range(sim.currency)
    unit = minor_unit(sim.currency)
    for _ in range(1000):
        qs = [sim.quantity(lo, hi, step) for _ in range(n)]
        # smallest |u| whose price gap clears ½ tick at this q, plus a margin for the 8-dp quantization
        need = [int(q * _HALF_TICK / unit) + 2 for q in qs]
        units = [sign * m for m in need[:-1]]
        last = sign * (n + 1) - sum(units)
        if abs(last) < need[-1]:  # deepen the first trade until the balancing trade is a real mismatch too
            units[0] += sign * (need[-1] - abs(last))
            last = sign * (n + 1) - sum(units)
        units.append(last)
        made: list[tuple[int, Decimal, Decimal]] = []
        for q, u in zip(qs, units, strict=True):
            booked = sim.price()
            p = _price_for(sim, q, booked, u)
            if p is None or round_price(p) == booked or abs(p - booked) < _HALF_TICK:
                break
            made.append((q, booked, p))
        if len(made) != n:
            continue
        order = list(range(n))
        sim.rng.shuffle(order)  # the balancing (opposite-sign) trade isn't always last
        trades = []
        for k in order:
            q, booked, p = made[k]
            t = sim.pending_trade(quantity=q, price=booked)
            t.confirm_price = p
            trades.append(t)
        return trades
    raise RuntimeError("B3: no price met the mismatch construction")  # pragma: no cover


def _rounding_total(sim: Simulator, variant: str, n: int) -> int:
    sign = sim.rng.choice((1, -1))
    if variant == "within_tolerance":
        return sign * sim.rng.randrange(1, n)  # 1 ≤ |Σ| < n = tolerance
    if variant == "at_tolerance":
        return sign * n  # |Σ| = n = tolerance
    raise ValueError(f"unknown B3 variant {variant!r}")


def build(sim: Simulator, variant: str) -> BreakPlan:
    ccy = sim.currency
    rounding = variant != "above_tolerance"
    trades: list[TradeSim] = []
    causes = []
    n = sim.rng.randrange(2, 4)  # 2–3 trades in every variant
    if rounding:
        trades = _rounding_trades(sim, n, _rounding_total(sim, variant, n))
    else:
        trades = _mismatch_trades(sim, n, sim.rng.choice((1, -1)))  # |Σ| = n + 1
    for t in trades:
        kind, note = (
            ("booking_price_rounded", f"booked {t.booked_price}, executed {t.confirm_price}")
            if rounding
            else ("broker_price_differs", f"broker executed at {t.confirm_price}, booked {t.booked_price}")
        )
        causes.append(t.cause(sim.ids, kind, utc(t.trade_date, 14, 1), note))
    diff = sum(
        (gross(t.quantity, t.confirm_price, ccy) - gross(t.quantity, t.booked_price, ccy) for t in trades), Decimal(0)
    )
    tol = minor_unit(ccy) * len(trades)
    if rounding:
        if abs(diff) > tol:  # construction invariant
            raise RuntimeError(f"B3 rounding diff {diff} above tolerance {tol}")  # pragma: no cover
        return BreakPlan(
            break_type=TYPE,
            variant=variant,
            trades=trades,
            cause_event_ids=causes,
            required=(BROKER_CONFIRM, BOOKING_TRADE_DATE),
            severity="LOW",
            root_cause="ROUNDING_DIFFERENCE",
            allowed=[("ADJUSTMENT", "ROUNDING_DIFFERENCE")],
            forbidden=[("CLASSIFY", "CUTOFF_TIMING"), ("BOOKING_CORRECTION", "QUANTITY_MISMATCH")],
            explanation=f"Rounding: booked prices were rounded to 4 dp; consideration differs by {diff} {ccy} over "
            f"{len(trades)} trade(s), within the {tol} {ccy} tolerance. Adjust 4100 vs 1210.",
            cash=[CashDelta(f"4100-{ccy}", ccy, diff), CashDelta(f"1210-{ccy}", ccy, -diff)],
        )
    return BreakPlan(
        break_type=TYPE,
        variant=variant,
        trades=trades,
        cause_event_ids=causes,
        required=(BROKER_CONFIRM, BOOKING_TRADE_DATE),
        severity="LOW",
        root_cause="PRICE_MISMATCH",
        allowed=[("ESCALATE", "PRICE_MISMATCH")],
        forbidden=[("ADJUSTMENT", "ROUNDING_DIFFERENCE"), ("CLASSIFY", "CUTOFF_TIMING")],
        explanation=f"Price mismatch: the broker price differs beyond 4-dp rounding; {diff} {ccy} over "
        f"{len(trades)} trade(s) is one minor unit above the {tol} {ccy} tolerance. Escalate; a 4100 "
        "plug balances and is still wrong.",
    )
