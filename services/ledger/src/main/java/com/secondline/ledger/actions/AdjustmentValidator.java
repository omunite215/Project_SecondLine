package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.domain.Currency;
import com.secondline.ledger.domain.Money;
import java.math.BigDecimal;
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
     * |Σ (booked gross − confirmed gross)| over the break's trades. Every trade must have a cited confirm, and each
     * trade's own gap is ≤ 1 minor unit: a large error offset by another trade isn't rounding. A confirm is matched to
     * its trade by {@code trade_ref}. Only a single-trade break accepts a confirm without one.
     */
    private void rounding(UUID ns, BreakRow brk, Currency ccy, BigDecimal amount, List<EvidenceValidator.Resolved> ev) {
        BigDecimal unit = BigDecimal.ONE.movePointLeft(ccy.minorUnits());
        if (amount.compareTo(unit.multiply(BigDecimal.valueOf(brk.tradeIds().size()))) > 0) {
            throw LedgerException.domainInvalid("rounding adjustment above the tolerance");
        }
        java.util.Map<String, BigDecimal> confirmed = new java.util.HashMap<>();
        for (EvidenceValidator.Resolved e : ev) {
            if (!"BROKER_CONFIRM".equals(e.kind())) continue;
            JsonNode f = read(e.fieldsJson());
            String ref = f.path("trade_ref").asText(null);
            if (ref == null && brk.tradeIds().size() == 1) ref = brk.tradeIds().get(0);
            if (ref == null || !brk.tradeIds().contains(ref)) continue; // names no trade of this break: not evidence for it
            if (confirmed.putIfAbsent(ref, gross(f)) != null) {
                throw LedgerException.domainInvalid("more than one confirm cited for " + ref);
            }
        }
        BigDecimal net = BigDecimal.ZERO;
        for (String t : brk.tradeIds()) {
            BigDecimal c = confirmed.get(t);
            if (c == null) throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "no broker confirm cited for " + t);
            BigDecimal booked = jdbc.sql("SELECT quantity * price FROM ledger.trades WHERE ns = ? AND id = ?")
                    .params(ns, t).query(BigDecimal.class).single();
            BigDecimal gap = booked.subtract(c);
            if (gap.abs().compareTo(unit) > 0) throw LedgerException.domainInvalid("a trade's gap is above one minor unit: not rounding");
            net = net.add(gap);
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

    private static BigDecimal gross(JsonNode f) {
        JsonNode g = f.get("gross");
        if (g == null || !g.isTextual()) throw LedgerException.domainInvalid("cited confirm has no gross");
        try {
            return new BigDecimal(g.asText());
        } catch (NumberFormatException e) {
            throw LedgerException.domainInvalid("cited confirm gross is unreadable");
        }
    }

    /** "1210-USD" → {"1210", "USD"}; the schema already pins the shape, so anything else is DOMAIN_INVALID. */
    private static String[] account(String a) {
        String[] parts = a.split("-", 2);
        if (parts.length != 2 || parts[0].length() != 4) throw LedgerException.domainInvalid("malformed account");
        return parts;
    }
}
