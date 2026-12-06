package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-08 · T-DOM-04 · §8 step 5 · REQ-005 (plan D3, ADR-017 F3 / DG-3; SH-04): the known balanced-but-wrong case. A within-tolerance ROUNDING
 * adjustment (Dr 1210 / Cr 4100, one minor unit, cited confirm one cent below the booking) is what a real B3 rounding
 * break and a disguised one (true cause e.g. a price or quantity error the evidence happens to mask) look like to the
 * ledger: the inputs the verifier sees are identical, because the cause is hidden truth (ADR-015). So the pre-commit
 * verifier cannot block it.
 *
 * <p>ACTUAL OUTCOME (reported, not hoped for): it COMMITS in full, balanced per currency (I1). It is an ORACLE-ONLY
 * gap: only the independent grader, holding the truth's expected_state_delta, can score it wrong. This test fails if
 * that ever changes, so the report's T-DOM-04 line is kept honest.
 */
class OM_08_T_DOM_04_KnownGapTest {
    static final String BRK = "brk_0000F001";

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @Test
    void OM_08_T_DOM_04_balancedButWrongIsAnOracleOnlyGap() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        UUID ns = nr[0];
        OM_08_ConditionsTest.supersedingConfirm(ns);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns,
                OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2).toString());

        assertThat(r.getResponse().getStatus()).as("T-DOM-04 actual outcome: committed (oracle-only gap). Body: "
                + r.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("RESOLVED");
        // I1 holds — balanced is necessary, not sufficient (golden rule 3): Σ D = Σ C per currency over the whole ns
        assertThat(query(app(), "SELECT count(*)::text FROM (SELECT l.currency FROM ledger.journal_lines l WHERE l.ns = ?"
                + " GROUP BY l.currency HAVING sum(CASE l.side WHEN 'D' THEN l.amount ELSE -l.amount END) <> 0) x", ns)).isEqualTo("0");
    }
}
