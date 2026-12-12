package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.math.BigDecimal;
import java.util.Map;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 §8 step 5 for CLASSIFY (I5; ADR-017 B1). TIMING / PARTIAL_SETTLEMENT must agree with the claimed cause;
 * NO_BREAK closes the break, which needs supporting state (I5): no cash or quantity difference left on the break.
 */
@Component
public class ClassifyValidator {
    static final Map<String, String> CAUSE = Map.of("TIMING", "CUTOFF_TIMING", "PARTIAL_SETTLEMENT", "PARTIAL_SETTLEMENT");
    private final JdbcClient jdbc;

    public ClassifyValidator(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void validate(UUID ns, BreakRow brk, JsonNode p, String reasonCode) {
        String c = p.path("classification").asText();
        if ("NO_BREAK".equals(c)) {
            Object[] d = jdbc.sql("SELECT cash_difference, quantity_difference FROM ledger.breaks WHERE ns = ? AND id = ?")
                    .params(ns, brk.id()).query((rs, i) -> new Object[] {rs.getBigDecimal(1), rs.getBigDecimal(2)}).single();
            if (nonZero((BigDecimal) d[0]) || nonZero((BigDecimal) d[1])) {
                throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "a difference remains on the break; nothing supports closing it");
            }
            return;
        }
        if (!reasonCode.equals(CAUSE.get(c))) throw LedgerException.domainInvalid("classification does not match the claimed cause");
    }

    private static boolean nonZero(BigDecimal v) {
        return v != null && v.signum() != 0;
    }
}
