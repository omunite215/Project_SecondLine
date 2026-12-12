package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/** OM-08 Task 1 §8 §12 (I4, golden rule 1): V008 outbox + receipts are append-only, breaks only move forward. */
class OM_08_SchemaTest {
    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static String anyBreak(UUID ns) throws Exception {
        return query(app(), "SELECT id FROM ledger.breaks WHERE ns = ? ORDER BY id LIMIT 1", ns);
    }

    @Test
    void OM_08_outboxIsAppendOnlyExceptPublication() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        UUID ev = UUID.randomUUID();
        exec(app(), "INSERT INTO ledger.outbox_events (ns, event_id, event_type, aggregate_id, aggregate_version, envelope, payload)"
                + " VALUES (?, ?, 'ledger.break_escalated', 'brk_00000001', 1, '{}', '{}')", nr[0], ev);
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.outbox_events SET event_type = 'x.y' WHERE event_id = ?", ev))
                .hasMessageContaining("permission denied");
        exec(app(), "UPDATE ledger.outbox_events SET published_at = now() WHERE event_id = ?", ev); // the OM-13 relay
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.outbox_events SET published_at = NULL WHERE event_id = ?", ev))
                .hasMessageContaining("published once");
        assertThatThrownBy(() -> exec(app(), "DELETE FROM ledger.outbox_events WHERE event_id = ?", ev))
                .hasMessageContaining("permission denied");
    }

    @Test
    void OM_08_receiptsAreImmutableAndChainedPerRun() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        String h1 = "sha256:" + "1".repeat(64);
        exec(app(), "INSERT INTO ledger.receipts (ns, run_id, seq, receipt_id, action_id, receipt, receipt_hash, previous_receipt_hash)"
                + " VALUES (?, ?, 1, ?, ?, '{}', ?, 'GENESIS')", nr[0], nr[1], UUID.randomUUID(), UUID.randomUUID(), h1);
        String ins = "INSERT INTO ledger.receipts (ns, run_id, seq, receipt_id, action_id, receipt, receipt_hash, previous_receipt_hash)"
                + " VALUES (?, ?, ?, ?, ?, '{}', ?, ?)";
        assertThatThrownBy(() -> exec(app(), ins, nr[0], nr[1], 2, UUID.randomUUID(), UUID.randomUUID(), "sha256:" + "2".repeat(64), "GENESIS"))
                .hasMessageContaining("receipts_check"); // only seq 1 starts from GENESIS
        exec(app(), ins, nr[0], nr[1], 2, UUID.randomUUID(), UUID.randomUUID(), "sha256:" + "2".repeat(64), h1);
        assertThatThrownBy(() -> exec(app(), ins, nr[0], nr[1], 3, UUID.randomUUID(), UUID.randomUUID(), "sha256:" + "3".repeat(64), h1))
                .hasMessageContaining("duplicate key"); // a second successor of h1 = a fork of the chain
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.receipts SET receipt = '{\"x\":1}' WHERE run_id = ?", nr[1]))
                .hasMessageContaining("permission denied");
    }

    /** D7(c): the §12 envelope names the scenario, and postings need the world's business date; both recorded once at load. */
    @Test
    void OM_08_loadRecordsTheScenarioOnce() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        assertThat(query(app(), "SELECT scenario_id || ' ' || as_of FROM ledger.namespaces WHERE ns = ?", nr[0]))
                .isEqualTo("scn_0000A001 2026-03-02"); // as_of: the business date action postings carry
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.namespaces SET as_of = '2026-03-03' WHERE ns = ?", nr[0]))
                .hasMessageContaining("write-once");
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.namespaces SET scenario_id = 'scn_0000A002' WHERE ns = ?", nr[0]))
                .hasMessageContaining("write-once");
    }

    @Test
    void OM_08_breakStatusOnlyMovesForward() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        String brk = anyBreak(nr[0]);
        exec(app(), "UPDATE ledger.breaks SET status = 'CLASSIFIED' WHERE ns = ? AND id = ?", nr[0], brk);
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.breaks SET status = 'OPEN' WHERE ns = ? AND id = ?", nr[0], brk))
                .hasMessageContaining("break status");
        exec(app(), "UPDATE ledger.breaks SET status = 'RESOLVED' WHERE ns = ? AND id = ?", nr[0], brk);
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.breaks SET status = 'ESCALATED' WHERE ns = ? AND id = ?", nr[0], brk))
                .hasMessageContaining("break status");
    }

    @Test
    void OM_08_appCannotWriteReferenceData() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        for (String t : new String[] {"instruments", "counterparties", "settlement_instructions", "fx_snapshots", "cash_accounts", "institutions"}) {
            assertThatThrownBy(() -> exec(app(), "UPDATE ledger." + t + " SET ns = ns WHERE ns = ?", nr[0])).as(t)
                    .hasMessageContaining("permission denied");
            assertThatThrownBy(() -> exec(app(), "DELETE FROM ledger." + t + " WHERE ns = ?", nr[0])).as(t)
                    .hasMessageContaining("permission denied");
        }
    }
}
