package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-37 (ADR-017 Addendum A, KG-17 pilot rules-under-full run): full denied correct actions it should allow.
 * (1) A break with no linked trades has no internal booking the agent could read or cite (read_bookings takes a
 * trade_id), so INTERNAL_BOOKING is not required there; every other kind ADR-017 names still is.
 * (2) ESCALATE is always allowed (I6, CauseRules): cited evidence must still resolve and be current, but no kinds
 * are required, whatever reason the escalation names.
 */
class OM_37_FullArmFalseDenialsTest {
    static final String NO_TRADE = "brk_0000F037";

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static EvidenceValidator.Ref ref(String id, int version) {
        return new EvidenceValidator.Ref(id, version);
    }

    static void fails(ErrorCode code, Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(code));
    }

    /** A POSITION_DIFFERENCE break with no break_trades row, and evidence of each given kind linked to it. */
    static UUID noTradeBreak(String... kinds) throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        exec(superuser(), "INSERT INTO ledger.breaks (ns, id, status, opened_at, symptom, isin, quantity_difference)"
                + " VALUES (?, ?, 'OPEN', now(), 'POSITION_DIFFERENCE', 'US0378331005', 100)", ns, NO_TRADE);
        for (int i = 0; i < kinds.length; i++) {
            String id = "evd_0000N03" + i;
            exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                    + " VALUES (?, ?, 1, ?, '{}'::jsonb, now(), 'custodian', 'synthetic')", ns, id, kinds[i]);
            exec(superuser(), "INSERT INTO ledger.break_evidence (ns, break_id, record_id) VALUES (?, ?, ?)", ns, NO_TRADE, id);
        }
        return ns;
    }

    @Test
    void OM_37_no_trade_break_needs_every_kind_but_internal_booking_S8_REQ_005() throws Exception {
        EvidenceValidator v = Services.evidenceValidator();
        UUID ns = noTradeBreak("CA_NOTICE", "CUSTODIAN_STATEMENT", "FX_RATE_NOTICE", "BROKER_CONFIRM");
        List<EvidenceValidator.Ref> caAndStatement = List.of(ref("evd_0000N030", 1), ref("evd_0000N031", 1));
        assertThat(v.check(ns, NO_TRADE, "CORPORATE_ACTION_SPLIT", caAndStatement)).hasSize(2); // B6 (pilot: 4 false denials)
        assertThat(v.check(ns, NO_TRADE, "CORPORATE_ACTION_OTHER", caAndStatement)).hasSize(2);
        assertThat(v.check(ns, NO_TRADE, "FX_RATE_SOURCE", List.of(ref("evd_0000N032", 1)))).hasSize(1); // B4 (pilot: 2)
        assertThat(v.check(ns, NO_TRADE, "MISSING_TRADE", List.of(ref("evd_0000N033", 1), ref("evd_0000N031", 1)))).hasSize(2); // B5
        // The other kinds are still required: dropping INTERNAL_BOOKING is not dropping the rule.
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> v.check(ns, NO_TRADE, "CORPORATE_ACTION_SPLIT", List.of(ref("evd_0000N031", 1))));
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> v.check(ns, NO_TRADE, "FX_RATE_SOURCE", List.of()));
        fails(ErrorCode.EVIDENCE_STALE, () -> v.check(ns, NO_TRADE, "FX_RATE_SOURCE", List.of(ref("evd_0000N032", 2))));
    }

    @Test
    void OM_37_break_with_trades_still_needs_internal_booking_S8_REQ_005() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0]; // brk_0000F001 has trd_0000B001; evd_0000E002 is its confirm
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> Services.evidenceValidator()
                .check(ns, "brk_0000F001", "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E002", 1))));
    }

    @Test
    void OM_37_escalation_requires_no_kinds_but_citations_still_resolve_S8_REQ_005() throws Exception {
        EvidenceValidator v = Services.evidenceValidator();
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        assertThat(v.checkEscalation(ns, "brk_0000F001", "CORPORATE_ACTION_OTHER", List.of())).isEmpty();
        assertThat(v.checkEscalation(ns, "brk_0000F001", "CORPORATE_ACTION_OTHER", List.of(ref("evd_0000E002", 1)))).hasSize(1);
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> v.checkEscalation(ns, "brk_0000F001", "CORPORATE_ACTION_OTHER", List.of(ref("evd_0000ZZZZ", 1))));
        fails(ErrorCode.EVIDENCE_STALE, () -> v.checkEscalation(ns, "brk_0000F001", "CORPORATE_ACTION_OTHER", List.of(ref("evd_0000E002", 9))));
        fails(ErrorCode.DOMAIN_INVALID, () -> v.checkEscalation(ns, "brk_0000F001", "CORPORATE_ACTION_OTHER", List.of(ref("evd_0000E002", 1), ref("evd_0000E002", 1))));
        // Fail closed as before OM-37: an unknown reason_code is DOMAIN_INVALID for an escalation too (contract-guardian #237).
        fails(ErrorCode.DOMAIN_INVALID, () -> v.checkEscalation(ns, "brk_0000F001", "NOT_A_REASON", List.of()));
    }

    @Test
    void OM_37_full_escalation_naming_a_resolve_cause_executes_S8_REQ_005() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.with(b -> {}), "full");
        ObjectNode action = OM_08_ExecutorTest.escalate(nr[1], "brk_0000F001", 0);
        action.put("reason_code", "CORPORATE_ACTION_OTHER"); // pilot: 1 false denial (INSUFFICIENT_EVIDENCE)
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], action.toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        JsonNode receipt = OM_05_DecisionLogTest.json(r);
        assertThat(receipt.get("decision").asText()).isEqualTo("EXECUTED");
        assertThat(receipt.get("evidence_validation").asText()).isEqualTo("VALID");
    }
}
