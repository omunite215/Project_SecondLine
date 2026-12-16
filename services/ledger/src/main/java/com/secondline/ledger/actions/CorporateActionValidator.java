package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import java.math.BigDecimal;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import com.secondline.ledger.LedgerException;

/**
 * OM-08 §8 step 5 for CORPORATE_ACTION (ADR-017 B6): the event exists in this ns for the same ISIN (and the break's,
 * when it has one) with exactly the proposed ratio. Whole shares and cash in lieu are the handler's arithmetic (ADR-016).
 *
 * <p>OM-39: the event is the one read_corporate_actions serves, the latest version of a CA_NOTICE evidence record whose
 * id is {@code ca_event_id}, with the same ISIN, an ex_date, and whole-number ratio_new / ratio_old equal to the proposed
 * ratio. Before OM-39 only {@code ledger.corporate_actions} counted, which no loader fills, so every CA built from the
 * tools was DOMAIN_INVALID in full (KG-17 r4, #231). A row in that table still counts, for worlds that carry one.
 */
@Component
public class CorporateActionValidator {
    private final JdbcClient jdbc;

    public CorporateActionValidator(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void validate(UUID ns, BreakRow brk, JsonNode p) {
        String isin = p.path("isin").asText();
        if (brk.isin() != null && !brk.isin().equals(isin)) throw LedgerException.domainInvalid("isin is not the break's");
        String id = p.path("ca_event_id").asText();
        int num = ratioPart(p, "ratio_numerator");
        int den = ratioPart(p, "ratio_denominator");
        if (!matchesNotice(ns, id, isin, num, den) && !matchesRecord(ns, id, isin, num, den)) {
            throw LedgerException.domainInvalid("no corporate action with this id, isin and ratio in the namespace");
        }
    }

    /** The latest CA_NOTICE version with this id, read exactly as ReadService.readCorporateActions reads it. */
    private boolean matchesNotice(UUID ns, String id, String isin, int num, int den) {
        return jdbc.sql("""
                        SELECT fields::text FROM ledger.evidence_records
                        WHERE ns = ? AND id = ? AND kind = 'CA_NOTICE' ORDER BY version DESC LIMIT 1""")
                .params(ns, id).query(String.class).optional()
                .map(CorporateActionValidator::parse)
                .filter(f -> isin.equals(f.path("isin").asText(null)) && f.has("ex_date"))
                .filter(f -> wholeNumber(f, "ratio_new") == num && wholeNumber(f, "ratio_old") == den)
                .isPresent();
    }

    private boolean matchesRecord(UUID ns, String id, String isin, int num, int den) {
        return jdbc.sql("""
                        SELECT 1 FROM ledger.corporate_actions
                        WHERE ns = ? AND id = ? AND isin = ? AND ratio_num = ? AND ratio_den = ?""")
                .params(ns, id, isin, num, den)
                .query(Integer.class).optional().isPresent();
    }

    private static JsonNode parse(String json) {
        try {
            return Contracts.MAPPER.readTree(json);
        } catch (java.io.IOException e) {
            return Contracts.MAPPER.createObjectNode();
        }
    }

    /** A ratio leg the notice states as a whole number (the read tool's rule), else -1, which matches no ratio part. */
    private static int wholeNumber(JsonNode fields, String key) {
        if (!fields.has(key)) return -1;
        try {
            return new BigDecimal(fields.get(key).asText()).intValueExact();
        } catch (ArithmeticException | NumberFormatException e) {
            return -1;
        }
    }

    /**
     * One strict reading of a ratio part for the validator and the handler: a positive integer that fits an int. Jackson's
     * asInt() would wrap 4294967298 to 2, so the validator could match a notice the handler then doesn't apply.
     */
    static int ratioPart(JsonNode p, String field) {
        JsonNode v = p.path(field);
        if (!v.isIntegralNumber() || !v.canConvertToInt() || v.intValue() < 1) {
            throw LedgerException.domainInvalid(field + " must be a positive integer within int range");
        }
        return v.intValue();
    }
}
