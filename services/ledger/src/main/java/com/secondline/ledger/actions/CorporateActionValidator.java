package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import com.secondline.ledger.LedgerException;

/**
 * OM-08 §8 step 5 for CORPORATE_ACTION (ADR-017 B6): the event exists in this ns for the same ISIN (and the break's,
 * when it has one) with exactly the proposed ratio. Whole shares and cash in lieu are the handler's arithmetic (ADR-016).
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
        boolean matches = jdbc.sql("""
                        SELECT 1 FROM ledger.corporate_actions
                        WHERE ns = ? AND id = ? AND isin = ? AND ratio_num = ? AND ratio_den = ?""")
                .params(ns, p.path("ca_event_id").asText(), isin, ratioPart(p, "ratio_numerator"), ratioPart(p, "ratio_denominator"))
                .query(Integer.class).optional().isPresent();
        if (!matches) throw LedgerException.domainInvalid("no corporate action with this id, isin and ratio in the namespace");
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
