package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ActionType;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/**
 * OM-08 Task 7 §8 step 5 (I5, I6; ADR-017): which action types the CLAIMED cause permits (escalation-mandatory causes
 * allow only ESCALATE), classification must agree with the claimed cause, closing needs supporting state, and a
 * final break takes no further action.
 */
class OM_08_ClassifyEscalateTest {
    static final String BRK = "brk_0000F001"; // cash_difference -0.01

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static void fails(ErrorCode code, Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(code));
    }

    static ObjectNode classify(String c) {
        return Contracts.MAPPER.createObjectNode().put("classification", c);
    }

    @Test
    void OM_08_shortfallOrSsiCauseMustEscalate() throws Exception {
        BreakRow brk = Services.breaks().row(OM_05_DecisionLogTest.loadedRun()[0], BRK);
        for (String reason : List.of("CASH_SHORTFALL", "SSI_MISMATCH")) {
            for (ActionType t : List.of(ActionType.CLASSIFY, ActionType.ADJUSTMENT, ActionType.BOOKING_CORRECTION, ActionType.CORPORATE_ACTION)) {
                fails(ErrorCode.POLICY_DENIED, () -> CauseRules.check(t, reason, brk));
            }
            assertThatCode(() -> CauseRules.check(ActionType.ESCALATE, reason, brk)).doesNotThrowAnyException();
        }
    }

    @Test
    void OM_08_eachTypeOnlyUnderItsCauses() throws Exception {
        BreakRow brk = Services.breaks().row(OM_05_DecisionLogTest.loadedRun()[0], BRK);
        fails(ErrorCode.POLICY_DENIED, () -> CauseRules.check(ActionType.BOOKING_CORRECTION, "CUTOFF_TIMING", brk)); // ADR-017 B1
        fails(ErrorCode.POLICY_DENIED, () -> CauseRules.check(ActionType.CORPORATE_ACTION, "PRICE_MISMATCH", brk));
        assertThatCode(() -> CauseRules.check(ActionType.BOOKING_CORRECTION, "QUANTITY_MISMATCH", brk)).doesNotThrowAnyException();
        assertThatCode(() -> CauseRules.check(ActionType.CORPORATE_ACTION, "CORPORATE_ACTION_SPLIT", brk)).doesNotThrowAnyException();
        assertThatCode(() -> CauseRules.check(ActionType.ESCALATE, "PRICE_MISMATCH", brk)).doesNotThrowAnyException(); // escalating is always allowed
    }

    @Test
    void OM_08_finalBreakTakesNoAction() {
        for (String status : List.of("RESOLVED", "ESCALATED")) {
            BreakRow b = new BreakRow(BRK, status, 3, "USD", null, List.of("trd_0000B001"));
            fails(ErrorCode.STATE_CONFLICT, () -> CauseRules.check(ActionType.ESCALATE, "OTHER_ESCALATION", b));
        }
    }

    @Test
    void OM_08_classificationMustAgreeWithTheClaimedCause() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        BreakRow brk = Services.breaks().row(ns, BRK);
        assertThatCode(() -> Services.classifyValidator().validate(ns, brk, classify("TIMING"), "CUTOFF_TIMING")).doesNotThrowAnyException();
        assertThatCode(() -> Services.classifyValidator().validate(ns, brk, classify("PARTIAL_SETTLEMENT"), "PARTIAL_SETTLEMENT"))
                .doesNotThrowAnyException();
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.classifyValidator().validate(ns, brk, classify("TIMING"), "PRICE_MISMATCH"));
    }

    @Test
    void OM_08_classifyNoBreakWithoutSupportIsInsufficient() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        BreakRow brk = Services.breaks().row(ns, BRK);
        // I5: NO_BREAK closes the break; with a -0.01 difference still on the book there is nothing to support it
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> Services.classifyValidator().validate(ns, brk, classify("NO_BREAK"), "CUTOFF_TIMING"));
        exec(superuser(), "UPDATE ledger.breaks SET cash_difference = 0 WHERE ns = ? AND id = ?", ns, BRK);
        assertThatCode(() -> Services.classifyValidator().validate(ns, brk, classify("NO_BREAK"), "CUTOFF_TIMING")).doesNotThrowAnyException();
    }
}
