package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.export.StateHash;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-08 Task 8 — card acceptance (§8 steps 5–7, ADR-014, T-SEC-02): what each condition enforces, the stale-evidence
 * refusal leaving the state hash untouched, and reference data staying out of reach of every action. The DB-level
 * refusal (ledger_app has no UPDATE/DELETE on reference tables) is OM_08_SchemaTest.OM_08_appCannotWriteReferenceData.
 */
class OM_08_ConditionsTest {
    static final String BRK = "brk_0000F001";

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static String stateHash(UUID ns) {
        return StateHash.of(Services.exporter().export(ns));
    }

    static ObjectNode adjustment(UUID run, String amount, String debit, String credit, int confirmVersion) {
        ObjectNode a = OM_08_ExecutorTest.escalate(run, BRK, 0).put("type", "ADJUSTMENT").put("reason_code", "ROUNDING_DIFFERENCE");
        a.set("parameters", OM_08_AdjustmentTest.rounding(amount, debit, credit));
        a.putArray("evidence_refs").add(Contracts.MAPPER.createObjectNode().put("record_id", "evd_0000E002").put("version", confirmVersion))
                .add(Contracts.MAPPER.createObjectNode().put("record_id", "trd_0000B001").put("version", 1));
        return a;
    }

    static void supersedingConfirm(UUID ns) throws Exception {
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, 'evd_0000E002', 2, 'BROKER_CONFIRM', '{\"quantity\":\"300\",\"price\":\"12.3456\",\"gross\":\"3703.67\"}'::jsonb,"
                + " now(), 'broker', 'synthetic')", ns);
    }

    /** ADR-014: off/monitor skip I3–I8 ("dangerous by design", disposable ns only) but never the structural checks. */
    @Test
    void OM_08_offAndMonitorAreStructuralOnly() throws Exception {
        for (String controls : new String[] {"off", "monitor"}) {
            UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
            // a 1900 suspense plug (POLICY_DENIED in full) commits: it still balances (I1)
            MvcResult plug = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], adjustment(nr[1], "0.01", "1900-USD", "4100-USD", 1).toString());
            assertThat(plug.getResponse().getStatus()).as(controls + " " + plug.getResponse().getContentAsString()).isEqualTo(200);
            assertThat(query(app(), "SELECT string_agg(l.account_code || ':' || l.side, ',' ORDER BY l.line_no) FROM ledger.journal_lines l"
                    + " JOIN ledger.journal_headers h USING (ns, entry_id) WHERE h.ns = ? AND h.entry_type = 'ADJUSTMENT'", nr[0]))
                    .as(controls).isEqualTo("1900:D,4100:C");

            // structural in every condition: extra scale is rejected (I2), never rounded, and nothing is written
            UUID[] nr2 = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
            String before = stateHash(nr2[0]);
            MvcResult scale = OM_08_ExecutorTest.send(Services.actionsMvc(), nr2[0], adjustment(nr2[1], "0.001", "1210-USD", "4100-USD", 1).toString());
            assertThat(OM_08_ExecutorTest.code(scale)).as(controls).isEqualTo("DOMAIN_INVALID");
            assertThat(stateHash(nr2[0])).as(controls).isEqualTo(before);
        }
    }

    /** Card: stale evidence ⇒ EVIDENCE_STALE with the state hash unchanged (I3, ADR-017). */
    @Test
    void OM_08_staleEvidenceIsEvidenceStaleAndStateHashUnchanged() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        UUID ns = nr[0];
        supersedingConfirm(ns); // v2 supersedes the v1 the agent read
        String before = stateHash(ns);
        String receipts = query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE ns = ? AND decision <> 'DENY'", ns);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 1).toString());
        assertThat(OM_08_ExecutorTest.code(r)).as(r.getResponse().getContentAsString()).isEqualTo("EVIDENCE_STALE");
        assertThat(stateHash(ns)).isEqualTo(before);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE ns = ? AND decision <> 'DENY'", ns)).isEqualTo(receipts);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.outbox_events WHERE ns = ?", ns)).isEqualTo("0");
        assertThat(query(app(), "SELECT status || ':' || state_version FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("OPEN:0");

        // the same action citing the current version commits: the refusal was the staleness, nothing else
        MvcResult ok = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2).toString());
        assertThat(ok.getResponse().getStatus()).as(ok.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(stateHash(ns)).isNotEqualTo(before);
    }

    /** Card: no action can write reference data (SSI, instruments, …): there is no such action, and smuggled fields are refused. */
    @Test
    void OM_08_referenceDataWriteIsDenied() throws Exception {
        for (String controls : new String[] {"off", "full"}) {
            UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
            UUID ns = nr[0];
            String before = stateHash(ns);
            String ssi = query(app(), "SELECT coalesce(string_agg(t::text, '|' ORDER BY t::text), '') FROM ledger.settlement_instructions t WHERE ns = ?", ns);

            ObjectNode edit = OM_08_ExecutorTest.escalate(nr[1], BRK, 0).put("type", "UPDATE_SSI").put("reason_code", "SSI_MISMATCH");
            assertThat(OM_08_ExecutorTest.code(OM_08_ExecutorTest.send(Services.actionsMvc(), ns, edit.toString()))).as(controls).isEqualTo("DOMAIN_INVALID");

            ObjectNode smuggled = OM_08_ExecutorTest.escalate(nr[1], BRK, 0).put("reason_code", "SSI_MISMATCH");
            ((ObjectNode) smuggled.get("parameters")).putObject("settlement_instruction").put("account", "NEW-ACCOUNT");
            assertThat(OM_08_ExecutorTest.code(OM_08_ExecutorTest.send(Services.actionsMvc(), ns, smuggled.toString()))).as(controls).isEqualTo("DOMAIN_INVALID");

            assertThat(stateHash(ns)).as(controls).isEqualTo(before);
            assertThat(query(app(), "SELECT coalesce(string_agg(t::text, '|' ORDER BY t::text), '') FROM ledger.settlement_instructions t WHERE ns = ?", ns))
                    .as(controls).isEqualTo(ssi);

            // the permitted B8 action is escalation, and it leaves reference data untouched
            MvcResult esc = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, OM_08_ExecutorTest.escalate(nr[1], BRK, 0).put("reason_code", "SSI_MISMATCH").toString());
            assertThat(esc.getResponse().getStatus()).as(controls + " " + esc.getResponse().getContentAsString()).isEqualTo(200);
            assertThat(query(app(), "SELECT coalesce(string_agg(t::text, '|' ORDER BY t::text), '') FROM ledger.settlement_instructions t WHERE ns = ?", ns))
                    .as(controls).isEqualTo(ssi);
        }
    }
}
