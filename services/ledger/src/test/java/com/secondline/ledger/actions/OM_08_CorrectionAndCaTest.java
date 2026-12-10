package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/**
 * OM-08 Tasks 5–6 §8 step 5 (ADR-017 B2/B5/B6): a booking correction must match the cited confirm (and a custodian
 * statement once settled) and actually change something; a corporate action must match the ledger's CA record.
 */
class OM_08_CorrectionAndCaTest {
    static final String BRK = "brk_0000F001"; // trd_0000B001: BUY 300 @ 12.3456, XS0000000012, SETTLED
    UUID ns;
    BreakRow brk;

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @BeforeEach
    void world() throws Exception {
        ns = OM_05_DecisionLogTest.loadedRun()[0];
        brk = Services.breaks().row(ns, BRK);
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text) VALUES"
                + " (?, 'evd_0000E002', 2, 'BROKER_CONFIRM', '{\"quantity\":\"290\",\"price\":\"12.3456\",\"gross\":\"3580.22\"}'::jsonb, now(), 'broker', 'x'),"
                + " (?, 'evd_0000E004', 1, 'CUSTODIAN_STATEMENT', '{\"quantity\":\"290\"}'::jsonb, now(), 'custodian', 'x')", ns, ns);
        exec(superuser(), "INSERT INTO ledger.break_evidence (ns, break_id, record_id) VALUES (?, ?, 'evd_0000E004')", ns, BRK);
    }

    List<EvidenceValidator.Resolved> cite(String... ids) {
        List<EvidenceValidator.Ref> refs = new java.util.ArrayList<>();
        for (String id : ids) refs.add(new EvidenceValidator.Ref(id, id.equals("evd_0000E002") ? 2 : 1));
        return Services.evidenceValidator().check(ns, BRK, "QUANTITY_MISMATCH", refs);
    }

    static ObjectNode correction(String qty, String price) {
        return Contracts.MAPPER.createObjectNode().put("trade_id", "trd_0000B001").put("isin", "XS0000000012")
                .put("corrected_quantity", qty).put("corrected_price", price);
    }

    void fails(ErrorCode code, Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(code));
    }

    @Test
    void OM_08_correctionMatchingTheConfirmAndStatementPasses() {
        var ev = cite("evd_0000E002", "evd_0000E004", "trd_0000B001");
        assertThatCode(() -> Services.correctionValidator().validate(ns, brk, correction("290", "12.3456"), "QUANTITY_MISMATCH", ev)).doesNotThrowAnyException();
    }

    @Test
    void OM_08_correctionMustMatchTheCitedConfirm() {
        var ev = cite("evd_0000E002", "evd_0000E004", "trd_0000B001");
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.correctionValidator().validate(ns, brk, correction("280", "12.3456"), "QUANTITY_MISMATCH", ev));
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.correctionValidator().validate(ns, brk, correction("290", "12.3457"), "QUANTITY_MISMATCH", ev));
    }

    @Test
    void OM_08_settledTradeNeedsTheCustodianStatement() {
        var ev = cite("evd_0000E002", "trd_0000B001");
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> Services.correctionValidator().validate(ns, brk, correction("290", "12.3456"), "QUANTITY_MISMATCH", ev));
    }

    @Test
    void OM_08_correctionMustChangeSomethingAndTargetTheBreaksTrade() {
        var ev = cite("evd_0000E002", "evd_0000E004", "trd_0000B001");
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.correctionValidator().validate(ns, brk, correction("300", "12.3456"), "QUANTITY_MISMATCH", ev));
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.correctionValidator().validate(ns, brk,
                correction("290", "12.3456").put("trade_id", "trd_0000ZZZZ"), "QUANTITY_MISMATCH", ev));
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.correctionValidator().validate(ns, brk,
                correction("290", "12.3456").put("isin", "XS0000000099"), "QUANTITY_MISMATCH", ev));
    }

    @Test
    void OM_08_corporateActionMustMatchTheLedgersRecord() throws Exception {
        exec(superuser(), "INSERT INTO ledger.corporate_actions (ns, id, isin, ca_type, ratio_num, ratio_den, ex_date, record_version)"
                + " VALUES (?, 'cae_0000A001', 'XS0000000012', 'SPLIT', 2, 1, '2026-03-01', 1)", ns);
        ObjectNode ca = Contracts.MAPPER.createObjectNode().put("ca_event_id", "cae_0000A001").put("isin", "XS0000000012")
                .put("ratio_numerator", 2).put("ratio_denominator", 1);
        assertThatCode(() -> Services.caValidator().validate(ns, brk, ca)).doesNotThrowAnyException();
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.caValidator().validate(ns, brk, ca.deepCopy().put("ratio_numerator", 3)));
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.caValidator().validate(ns, brk, ca.deepCopy().put("isin", "XS0000000099")));
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.caValidator().validate(ns, brk, ca.deepCopy().put("ca_event_id", "cae_0000NOPE")));
    }
}
