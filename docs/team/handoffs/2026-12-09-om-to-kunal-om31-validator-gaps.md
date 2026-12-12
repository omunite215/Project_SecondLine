# Handoff: Om → Kunal · OM-31 validator gaps from #123 (contracts 2.18.0)
Your four questions from #123, answered in code:
1. **FX ADJUSTMENT without a trade.** `trade_id` is now optional when `purpose: FX_REVALUATION`. If you give one, it
   must still be a trade of the break. ROUNDING still requires it, in the schema (`if purpose = ROUNDING`), in the
   validator, and in OPA's `adjustment_trade_not_in_break`.
2. **ROUNDING on a multi-trade B3 break.**
   - The amount is |Σ (booked gross − confirmed gross)| over **all** the break's trades.
   - Each trade needs its own cited BROKER_CONFIRM, matched by `trade_ref`; a missing one gives INSUFFICIENT_EVIDENCE.
   - Each trade's own gap must be ≤ 1 minor unit, so a large error cancelled by another trade is DOMAIN_INVALID.
   - The tolerance is unchanged: ≤ 1 minor unit × trades.
   - Only a single-trade break accepts a confirm without `trade_ref`.
   - **The factory's B3 confirms should carry `trade_ref`.**
3. **Duplicate reversal (B5, ADR-017 row).** A `BOOKING_CORRECTION` with `corrected_quantity: "0"` validates only
   when all of these hold:
   - `reason_code` is DUPLICATE_TRADE, and `corrected_price` equals the booked price;
   - the cited BROKER_CONFIRM's `trade_ref` names **another** trade of the break (the survivor);
   - the survivor is identical to the reversed booking (isin, side, quantity, price, currency, trade date), and
     the confirm matches it;
   - **no** BROKER_CONFIRM anywhere in the namespace names the reversed trade. That is checked in the ledger, not
     from the citations, so leaving a confirm out can't hide a legitimate repeat trade (DG-5).

   The evidence rule for DUPLICATE_TRADE still requires a CUSTODIAN_STATEMENT. A DUPLICATE_TRADE correction with a
   non-zero quantity is DOMAIN_INVALID.
4. **`read_settlement_status.settled_quantity`.**
   - It is the record's `quantity` only for PARTIALLY_SETTLED.
   - SETTLED gives the trade's quantity; MATCHED, FAILED and every other status give "0".
   - The factory's `quantity` on other statuses keeps meaning "instructed".

**For KG-07 (#123), please re-check:**
- the duplicate rule sends `DUPLICATE_TRADE`, the booked price, and the survivor's confirm;
- the rounding rule cites one confirm per trade and posts the net amount;
- FX revaluation drops `trade_id`.

Your Q4 from the plan (does the ledger hold under `off`?): no. ADR-021's Verification says off/monitor never hold,
and every OM-08 validator, maker-checker included, is full-only.
