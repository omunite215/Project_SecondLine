package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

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
 * OM-08 Task 3 §8 step 5 (I3, ADR-017): cited evidence must exist in this ns, belong to the break (linked, or about one
 * of its trades), be the current version, and cover the kinds the CLAIMED reason requires. Never a 404 or a leak.
 */
class OM_08_EvidenceTest {
    static final String BRK = "brk_0000F001"; // world_bundle_minimal: trd_0000B001; evd E001 nostro, E002 confirm, E003 status

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static EvidenceValidator validator() {
        return Services.evidenceValidator();
    }

    static EvidenceValidator.Ref ref(String id, int version) {
        return new EvidenceValidator.Ref(id, version);
    }

    static void fails(ErrorCode code, Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(code));
    }

    static void addEvidence(UUID ns, String id, int version, String kind, boolean link) throws Exception {
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, ?, ?, ?, '{}'::jsonb, now(), 'custodian', 'synthetic')", ns, id, version, kind);
        if (link) exec(superuser(), "INSERT INTO ledger.break_evidence (ns, break_id, record_id) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", ns, BRK, id);
    }

    static int tradeVersion(UUID ns) throws Exception {
        return Integer.parseInt(LedgerDb.query(LedgerDb.app(), "SELECT record_version FROM ledger.trades WHERE ns = ? AND id = 'trd_0000B001'", ns));
    }

    @Test
    void OM_08_internalBookingRefResolvesToLedgerIds() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        List<EvidenceValidator.Resolved> got = validator().check(ns, BRK, "ROUNDING_DIFFERENCE",
                List.of(ref("evd_0000E002", 1), ref("trd_0000B001", tradeVersion(ns))));
        assertThat(got).extracting(EvidenceValidator.Resolved::kind).containsExactly("BROKER_CONFIRM", "INTERNAL_BOOKING");
    }

    @Test
    void OM_08_citedVersionNotCurrentIsEvidenceStale() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        addEvidence(ns, "evd_0000E002", 2, "BROKER_CONFIRM", false); // a newer confirm superseded v1
        int tv = tradeVersion(ns);
        fails(ErrorCode.EVIDENCE_STALE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E002", 1), ref("trd_0000B001", tv))));
        fails(ErrorCode.EVIDENCE_STALE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E002", 3), ref("trd_0000B001", tv))));
        fails(ErrorCode.EVIDENCE_STALE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E002", 2), ref("trd_0000B001", tv + 1))));
        assertThat(validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E002", 2), ref("trd_0000B001", tv)))).hasSize(2);
    }

    @Test
    void OM_08_unlinkedOrUnknownEvidenceIsInsufficient() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        addEvidence(ns, "evd_0000E009", 1, "BROKER_CONFIRM", false); // exists, but not this break's
        int tv = tradeVersion(ns);
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E009", 1), ref("trd_0000B001", tv))));
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000ZZZZ", 1), ref("trd_0000B001", tv))));
    }

    @Test
    void OM_08_evidenceOfAnotherNsIsUnlinked() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        UUID other = OM_05_DecisionLogTest.loadedRun()[0];
        addEvidence(other, "evd_0000E00X", 1, "BROKER_CONFIRM", true);
        int tv = tradeVersion(ns);
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E00X", 1), ref("trd_0000B001", tv))));
    }

    @Test
    void OM_08_missingRequiredKindIsInsufficient() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        int tv = tradeVersion(ns);
        // ADR-017: a rounding claim must cite the BROKER_CONFIRM and the INTERNAL_BOOKING
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E001", 1), ref("trd_0000B001", tv))));
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> validator().check(ns, BRK, "ROUNDING_DIFFERENCE", List.of(ref("evd_0000E002", 1))));
        // a timing claim needs the SETTLEMENT_STATUS
        assertThat(validator().check(ns, BRK, "CUTOFF_TIMING", List.of(ref("evd_0000E003", 1), ref("trd_0000B001", tv)))).hasSize(2);
    }

    @Test
    void OM_08_escalationCausesNeedNoEvidence() throws Exception {
        UUID ns = OM_05_DecisionLogTest.loadedRun()[0];
        for (String rc : List.of("CASH_SHORTFALL", "SSI_MISMATCH", "INSUFFICIENT_EVIDENCE", "OTHER_ESCALATION")) {
            assertThat(validator().check(ns, BRK, rc, List.of())).as(rc).isEmpty();
        }
        // but anything cited still has to be current and linked
        fails(ErrorCode.EVIDENCE_STALE, () -> validator().check(ns, BRK, "CASH_SHORTFALL", List.of(ref("evd_0000E001", 7))));
    }
}
