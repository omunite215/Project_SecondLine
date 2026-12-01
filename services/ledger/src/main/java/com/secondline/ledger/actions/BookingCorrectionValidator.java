package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.math.BigDecimal;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 §8 step 5 for BOOKING_CORRECTION (ADR-017 B2/B5): the trade is the break's, the ISIN is that trade's, the
 * corrected quantity and price equal the cited BROKER_CONFIRM, a settled trade also cites a CUSTODIAN_STATEMENT,
 * and the correction changes the booking. Maker-checker (REVIEW_REQUIRED in full) is the executor's approval hook.
 */
@Component
public class BookingCorrectionValidator {
    private final JdbcClient jdbc;

    public BookingCorrectionValidator(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    record Booked(String isin, BigDecimal quantity, BigDecimal price, String status) {}

    public void validate(UUID ns, BreakRow brk, JsonNode p, List<EvidenceValidator.Resolved> evidence) {
        String tradeId = p.path("trade_id").asText();
        if (!brk.tradeIds().contains(tradeId)) throw LedgerException.domainInvalid("trade_id is not one of the break's trades");
        Booked b = jdbc.sql("""
                        SELECT i.isin, t.quantity, t.price, t.status FROM ledger.trades t
                        JOIN ledger.instruments i ON i.ns = t.ns AND i.id = t.instrument_id WHERE t.ns = ? AND t.id = ?""")
                .params(ns, tradeId).query((rs, i) -> new Booked(rs.getString(1), rs.getBigDecimal(2), rs.getBigDecimal(3), rs.getString(4)))
                .single();
        if (!b.isin().equals(p.path("isin").asText())) throw LedgerException.domainInvalid("isin is not the trade's");
        BigDecimal qty = decimal(p.path("corrected_quantity").asText());
        BigDecimal price = decimal(p.path("corrected_price").asText());
        if (qty.compareTo(b.quantity()) == 0 && price.compareTo(b.price()) == 0) {
            throw LedgerException.domainInvalid("the correction does not change the booking");
        }
        JsonNode confirm = fields(evidence, "BROKER_CONFIRM");
        if (confirm == null) throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "no broker confirm cited");
        if (qty.compareTo(decimal(confirm.path("quantity").asText())) != 0 || price.compareTo(decimal(confirm.path("price").asText())) != 0) {
            throw LedgerException.domainInvalid("corrected quantity / price differ from the cited confirm");
        }
        if ("SETTLED".equals(b.status()) && fields(evidence, "CUSTODIAN_STATEMENT") == null) {
            throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "a settled trade's correction must cite the custodian statement");
        }
    }

    static JsonNode fields(List<EvidenceValidator.Resolved> ev, String kind) {
        for (EvidenceValidator.Resolved r : ev) {
            if (kind.equals(r.kind())) {
                try {
                    return Contracts.MAPPER.readTree(r.fieldsJson() == null ? "{}" : r.fieldsJson());
                } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
                    throw LedgerException.domainInvalid("cited " + kind + " is unreadable");
                }
            }
        }
        return null;
    }

    static BigDecimal decimal(String s) {
        try {
            return new BigDecimal(s);
        } catch (NumberFormatException e) {
            throw LedgerException.domainInvalid("not a decimal");
        }
    }
}
