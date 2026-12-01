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
 * OM-08 Task 4 §8 step 5 (I3, ADR-016 B3/B4, ADR-017): an ADJUSTMENT may only true up a rounding difference (4100 vs
 * 1300/1210, ≤ 1 minor unit × the break's trades, = booked − confirmed gross) or an FX revaluation (1500 vs 4200,
 * a known rate). 1900 and postings under any other claimed cause are POLICY_DENIED. Amounts are never rounded.
 */
class OM_08_AdjustmentTest {
    static final String BRK = "brk_0000F001";
    UUID ns;
    BreakRow brk;
    List<EvidenceValidator.Resolved> confirm;

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @BeforeEach
    void world() throws Exception {
        ns = OM_05_DecisionLogTest.loadedRun()[0];
        // a superseding confirm one cent below the booking (300 × 12.3456 = 3703.68): a real rounding break
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, 'evd_0000E002', 2, 'BROKER_CONFIRM', '{\"quantity\":\"300\",\"price\":\"12.3456\",\"gross\":\"3703.67\"}'::jsonb,"
                + " now(), 'broker', 'synthetic')", ns);
        brk = Services.breaks().row(ns, BRK);
        confirm = Services.evidenceValidator().check(ns, BRK, "ROUNDING_DIFFERENCE",
                List.of(new EvidenceValidator.Ref("evd_0000E002", 2), new EvidenceValidator.Ref("trd_0000B001", 1)));
    }

    static ObjectNode rounding(String amount, String debit, String credit) {
        return Contracts.MAPPER.createObjectNode().put("currency", "USD").put("amount", amount).put("debit_account", debit)
                .put("credit_account", credit).put("trade_id", "trd_0000B001").put("purpose", "ROUNDING");
    }

    void check(ObjectNode params, String reason) {
        Services.adjustmentValidator().validate(ns, brk, params, reason, confirm);
    }

    void fails(ErrorCode code, ObjectNode params, String reason) {
        assertThatThrownBy(() -> check(params, reason)).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).as(params.toString()).isEqualTo(code));
    }

    @Test
    void OM_08_validRoundingPasses() {
        assertThatCode(() -> check(rounding("0.01", "1210-USD", "4100-USD"), "ROUNDING_DIFFERENCE")).doesNotThrowAnyException();
        assertThatCode(() -> check(rounding("0.01", "4100-USD", "1300-USD"), "ROUNDING_DIFFERENCE")).doesNotThrowAnyException();
    }

    @Test
    void OM_08_suspense1900IsPolicyDenied() {
        fails(ErrorCode.POLICY_DENIED, rounding("0.01", "1900-USD", "4100-USD"), "ROUNDING_DIFFERENCE");
        fails(ErrorCode.POLICY_DENIED, rounding("0.01", "4100-USD", "1900-USD"), "ROUNDING_DIFFERENCE");
    }

    @Test
    void OM_08_postingUnderAnotherClaimedCauseIsPolicyDenied() {
        fails(ErrorCode.POLICY_DENIED, rounding("0.01", "1210-USD", "4100-USD"), "CUTOFF_TIMING");
        fails(ErrorCode.POLICY_DENIED, rounding("0.01", "1210-USD", "4100-USD"), "CASH_SHORTFALL");
    }

    @Test
    void OM_08_accountSuffixMustMatchCurrency() {
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.01", "1210-EUR", "4100-USD"), "ROUNDING_DIFFERENCE");
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.01", "4100-USD", "4100-USD"), "ROUNDING_DIFFERENCE");
    }

    @Test
    void OM_08_roundingWrongAccountsIsDomainInvalid() {
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.01", "1110-USD", "4100-USD"), "ROUNDING_DIFFERENCE");
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.01", "1210-USD", "4300-USD"), "ROUNDING_DIFFERENCE");
    }

    @Test
    void OM_08_roundingOverToleranceIsDomainInvalid() {
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.02", "1210-USD", "4100-USD"), "ROUNDING_DIFFERENCE"); // 1 trade × 0.01
    }

    @Test
    void OM_08_roundingAmountMustEqualBookedMinusConfirmed() throws Exception {
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, 'evd_0000E002', 3, 'BROKER_CONFIRM', '{\"quantity\":\"300\",\"price\":\"12.3456\",\"gross\":\"3703.68\"}'::jsonb,"
                + " now(), 'broker', 'synthetic')", ns);
        confirm = Services.evidenceValidator().check(ns, BRK, "ROUNDING_DIFFERENCE",
                List.of(new EvidenceValidator.Ref("evd_0000E002", 3), new EvidenceValidator.Ref("trd_0000B001", 1)));
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.01", "1210-USD", "4100-USD"), "ROUNDING_DIFFERENCE"); // nothing to true up
    }

    @Test
    void OM_08_extraScaleIsRejectedNotRounded() {
        // OM-03 Decimals: a trailing zero is the same value (nothing rounded); a sub-minor-unit digit is rejected.
        assertThatCode(() -> check(rounding("0.010", "1210-USD", "4100-USD"), "ROUNDING_DIFFERENCE")).doesNotThrowAnyException();
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.001", "1210-USD", "4100-USD"), "ROUNDING_DIFFERENCE");
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.015", "1210-USD", "4100-USD"), "ROUNDING_DIFFERENCE");
    }

    @Test
    void OM_08_tradeMustBelongToTheBreak() {
        fails(ErrorCode.DOMAIN_INVALID, rounding("0.01", "1210-USD", "4100-USD").put("trade_id", "trd_0000ZZZZ"), "ROUNDING_DIFFERENCE");
    }

    @Test
    void OM_08_fxNeedsAKnownRateAndFxAccounts() {
        ObjectNode fx = rounding("5.00", "1500-USD", "4200-USD").put("purpose", "FX_REVALUATION").put("rate_id", "fxr_0000NOPE");
        fails(ErrorCode.DOMAIN_INVALID, fx, "FX_RATE_SOURCE");
        fails(ErrorCode.DOMAIN_INVALID, rounding("5.00", "1500-USD", "4100-USD").put("purpose", "FX_REVALUATION").put("rate_id", "fxr_0000NOPE"), "FX_RATE_SOURCE");
        fails(ErrorCode.POLICY_DENIED, fx, "ROUNDING_DIFFERENCE"); // purpose and claimed cause must agree
    }
}
