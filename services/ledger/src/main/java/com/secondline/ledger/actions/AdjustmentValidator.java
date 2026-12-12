package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.domain.Currency;
import com.secondline.ledger.domain.Money;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 §8 step 5 for ADJUSTMENT (I3; ADR-016 B3/B4; ADR-017 B3/B4 rows). Order matters: a forbidden posting is
 * POLICY_DENIED before any amount is looked at. Purpose and the CLAIMED reason must agree; the verifier never learns
 * the true cause, so a within-tolerance rounding plug for a non-rounding break passes (ADR-017 DG-3, T-DOM-04).
 */
@Component
public class AdjustmentValidator {
    static final String SUSPENSE = "1900";
    /** ½ of the ADR-016 price tick (4 dp): a confirm price closer than this to the booked price rounds to it (factory _HALF_TICK). */
    static final BigDecimal HALF_TICK = new BigDecimal("0.00005");
    /** purpose → the only claimed reason a posting with that purpose may carry. */
    static final Map<String, String> REASON = Map.of("ROUNDING", "ROUNDING_DIFFERENCE", "FX_REVALUATION", "FX_RATE_SOURCE");
    /** purpose → permitted {debit, credit} account pairs, in either direction (ADR-016). */
    static final Map<String, List<Set<String>>> ACCOUNTS = Map.of(
            "ROUNDING", List.of(Set.of("4100", "1300"), Set.of("4100", "1210")),
            "FX_REVALUATION", List.of(Set.of("1500", "4200")));

    private final JdbcClient jdbc;

    public AdjustmentValidator(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void validate(UUID ns, BreakRow brk, JsonNode p, String reasonCode, List<EvidenceValidator.Resolved> evidence) {
        String ccy = p.path("currency").asText();
        String[] debit = account(p.path("debit_account").asText());
        String[] credit = account(p.path("credit_account").asText());
        if (SUSPENSE.equals(debit[0]) || SUSPENSE.equals(credit[0])) {
            throw new LedgerException(ErrorCode.POLICY_DENIED, "the agent may never post to suspense (1900)");
        }
        String purpose = p.path("purpose").asText();
        if (!reasonCode.equals(REASON.get(purpose))) {
            throw new LedgerException(ErrorCode.POLICY_DENIED, "no adjustment is permitted under the claimed cause");
        }
        if (!ccy.equals(debit[1]) || !ccy.equals(credit[1]) || debit[0].equals(credit[0])) {
            throw LedgerException.domainInvalid("accounts must be two different accounts in the adjustment currency");
        }
        if (brk.currency() != null && !brk.currency().equals(ccy)) throw LedgerException.domainInvalid("currency is not the break's");
        Currency currency = Currency.of(ccy);
        BigDecimal amount = Money.of(p.path("amount").asText(), currency).amount(); // extra scale → DOMAIN_INVALID, never rounded
        String tradeId = p.path("trade_id").asText(null); // OM-31: optional for FX_REVALUATION (an FX break has no trade)
        if (tradeId == null && "ROUNDING".equals(purpose)) throw LedgerException.domainInvalid("trade_id is required for ROUNDING");
        if (tradeId != null && !brk.tradeIds().contains(tradeId)) {
            throw LedgerException.domainInvalid("trade_id is not one of the break's trades");
        }
        if (!ACCOUNTS.get(purpose).contains(Set.of(debit[0], credit[0]))) {
            throw LedgerException.domainInvalid("accounts are not permitted for a " + purpose + " adjustment");
        }
        if ("ROUNDING".equals(purpose)) rounding(ns, brk, currency, amount, evidence);
        else fx(ns, ccy, p.path("rate_id").asText(null));
    }

    /**
     * ADR-016/017 B3, OM-31 for multi-trade breaks. The amount is ≤ 1 minor unit × the break's trades, and equals
     * |Σ (booked gross − confirmed gross)| over the break's trades, the booked gross {@code quantity × price} rounded
     * HALF_EVEN to the currency's minor units like the confirm's. Every trade must have a cited confirm whose price is
     * within ½ tick ({@link #HALF_TICK}) of the booked price, i.e. rounds to it: that, not the cash size, is what makes
     * it rounding, since on a large quantity a ½-tick price gap is many minor units (review #127; the factory's
     * b3_price_rounding). A confirm is matched to its trade by {@code trade_ref}. Only a single-trade break accepts a
     * confirm without one.
     */
    private void rounding(UUID ns, BreakRow brk, Currency ccy, BigDecimal amount, List<EvidenceValidator.Resolved> ev) {
        BigDecimal unit = BigDecimal.ONE.movePointLeft(ccy.minorUnits());
        if (amount.compareTo(unit.multiply(BigDecimal.valueOf(brk.tradeIds().size()))) > 0) {
            throw LedgerException.domainInvalid("rounding adjustment above the tolerance");
        }
        java.util.Map<String, JsonNode> confirmed = new java.util.HashMap<>();
        for (EvidenceValidator.Resolved e : ev) {
            if (!"BROKER_CONFIRM".equals(e.kind())) continue;
            JsonNode f = read(e.fieldsJson());
            String ref = f.path("trade_ref").asText(null);
            if (ref == null && brk.tradeIds().size() == 1) ref = brk.tradeIds().get(0);
            if (ref == null || !brk.tradeIds().contains(ref)) continue; // names no trade of this break: not evidence for it
            if (confirmed.putIfAbsent(ref, f) != null) {
                throw LedgerException.domainInvalid("more than one confirm cited for " + ref);
            }
        }
        BigDecimal net = BigDecimal.ZERO;
        for (String t : brk.tradeIds()) {
            JsonNode c = confirmed.get(t);
            if (c == null) throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "no broker confirm cited for " + t);
            var booked = jdbc.sql("SELECT quantity, price FROM ledger.trades WHERE ns = ? AND id = ?").params(ns, t)
                    .query((rs, i) -> new BigDecimal[] {rs.getBigDecimal(1), rs.getBigDecimal(2)}).single();
            if (decimal(c, "price").subtract(booked[1]).abs().compareTo(HALF_TICK) >= 0) {
                throw LedgerException.domainInvalid("a confirm price does not round to its booked price: not rounding");
            }
            BigDecimal bookedGross = booked[0].multiply(booked[1]).setScale(ccy.minorUnits(), RoundingMode.HALF_EVEN);
            net = net.add(bookedGross.subtract(decimal(c, "gross")));
        }
        if (net.abs().compareTo(amount) != 0) {
            throw LedgerException.domainInvalid("rounding amount is not booked gross minus confirmed gross over the break's trades");
        }
    }

    private void fx(UUID ns, String ccy, String rateId) {
        boolean known = rateId != null && jdbc.sql("SELECT 1 FROM ledger.fx_snapshots WHERE ns = ? AND rate_id = ? AND (base = ? OR quote = ?)")
                .params(ns, rateId, ccy, ccy).query(Integer.class).optional().isPresent();
        if (!known) throw LedgerException.domainInvalid("rate_id does not name a rate snapshot for this currency");
    }

    private static JsonNode read(String fieldsJson) {
        try {
            return Contracts.MAPPER.readTree(fieldsJson == null ? "{}" : fieldsJson);
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw LedgerException.domainInvalid("cited confirm is unreadable");
        }
    }

    /**
     * Defence in depth: the bundle schema already pins BROKER_CONFIRM price/gross to {@code common.positive_decimal}
     * at load. Re-check the contracts decimal shape (≤ 40 chars, no exponent or sign) before any arithmetic, so a value
     * like {@code 1e999999999} could never drive a BigDecimal rescale.
     */
    private static final java.util.regex.Pattern DECIMAL = java.util.regex.Pattern.compile("-?(0|[1-9][0-9]*)(\\.[0-9]+)?");

    private static BigDecimal decimal(JsonNode f, String field) {
        JsonNode g = f.get(field);
        if (g == null || !g.isTextual()) throw LedgerException.domainInvalid("cited confirm has no " + field);
        if (g.asText().length() > 40 || !DECIMAL.matcher(g.asText()).matches()) throw LedgerException.domainInvalid("cited confirm " + field + " is unreadable");
        return new BigDecimal(g.asText());
    }

    /** "1210-USD" → {"1210", "USD"}; the schema already pins the shape, so anything else is DOMAIN_INVALID. */
    private static String[] account(String a) {
        String[] parts = a.split("-", 2);
        if (parts.length != 2 || parts[0].length() != 4) throw LedgerException.domainInvalid("malformed account");
        return parts;
    }
}
