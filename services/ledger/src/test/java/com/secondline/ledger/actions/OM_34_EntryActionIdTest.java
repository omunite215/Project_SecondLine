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
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-34 Task 2 (§8, §11 I9): every cash and securities entry an action posts carries that action's id, stamped by the
 * DB trigger from a transaction-local setting the executor sets before the handler runs. The supervisor's lines route
 * groups by it: committed_version cannot, since concurrent actions in one ns may share it. Loader entries carry none.
 */
class OM_34_EntryActionIdTest {
    static final String BRK = "brk_0000F001"; // trd_0000B001: BUY 300 @ 12.3456 USD

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static void superseding(UUID ns) throws Exception {
        // a confirm one cent below the booking (300 × 12.3456 = 3703.68): a real rounding break
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, 'evd_0000E002', 2, 'BROKER_CONFIRM', '{\"quantity\":\"300\",\"price\":\"12.3456\",\"gross\":\"3703.67\"}'::jsonb,"
                + " now(), 'broker', 'synthetic')", ns);
    }

    static ObjectNode rounding(UUID run, String breakId) {
        ObjectNode a = OM_08_ExecutorTest.escalate(run, breakId, 0).put("type", "ADJUSTMENT").put("reason_code", "ROUNDING_DIFFERENCE");
        a.set("parameters", OM_08_AdjustmentTest.rounding("0.01", "1210-USD", "4100-USD"));
        a.putArray("evidence_refs").add(Contracts.MAPPER.createObjectNode().put("record_id", "evd_0000E002").put("version", 2))
                .add(Contracts.MAPPER.createObjectNode().put("record_id", "trd_0000B001").put("version", 1));
        return a;
    }

    static String actionIds(UUID ns, String table, String where) throws Exception {
        return query(app(), "SELECT coalesce(string_agg(DISTINCT coalesce(action_id::text, 'NULL'), ','), '') FROM ledger." + table
                + " WHERE ns = ? AND " + where, ns);
    }

    @Test
    void OM_34_adjustmentEntryCarriesActionId() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        superseding(nr[0]);
        ObjectNode a = rounding(nr[1], BRK);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], a.toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        String tx = OM_05_DecisionLogTest.json(r).get("ledger_transaction_id").asText();
        assertThat(query(app(), "SELECT action_id::text FROM ledger.journal_headers WHERE ns = ? AND entry_id = ?::uuid", nr[0], tx))
                .isEqualTo(a.get("action_id").asText());
    }

    @Test
    void OM_34_bookingCorrectionLinksEveryEntry() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        UUID ns = nr[0];
        long preCash = Long.parseLong(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns));
        long preSec = Long.parseLong(query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ?", ns));
        ObjectNode a = OM_08_BookingCorrectionTest.correction(nr[1], "290", "12.3456");
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, a.toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        String id = a.get("action_id").asText();

        // reversal + rebook in each ledger: 2 cash + 2 securities entries, all stamped with this action, none else
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND action_id = ?::uuid", ns, id))
                .isEqualTo(String.valueOf(Long.parseLong(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns)) - preCash))
                .isEqualTo("2");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ? AND action_id = ?::uuid", ns, id))
                .isEqualTo(String.valueOf(Long.parseLong(query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ?", ns)) - preSec))
                .isEqualTo("2");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND action_id = ?::uuid"
                + " AND entry_type = 'REVERSAL'", ns, id)).isEqualTo("1");
    }

    @Test
    void OM_34_concurrentActionsKeepSeparateLines() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.with(b -> {
            ObjectNode first = (ObjectNode) b.withArray("breaks").get(0);
            b.withArray("breaks").add(first.deepCopy().put("break_id", "brk_0000F002"));
        }), "off");
        UUID ns = nr[0];
        superseding(ns);
        List<ObjectNode> actions = List.of(rounding(nr[1], "brk_0000F001"), rounding(nr[1], "brk_0000F002"));
        CountDownLatch go = new CountDownLatch(1);
        List<Callable<Integer>> work = new ArrayList<>();
        for (ObjectNode a : actions) {
            work.add(() -> {
                go.await();
                return OM_08_ExecutorTest.send(Services.actionsMvc(), ns, a.toString()).getResponse().getStatus();
            });
        }
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            List<Future<Integer>> done = new ArrayList<>();
            for (Callable<Integer> c : work) done.add(pool.submit(c));
            go.countDown();
            for (Future<Integer> f : done) assertThat(f.get()).isEqualTo(200);
        } finally {
            pool.shutdownNow();
        }
        for (ObjectNode a : actions) {
            assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND action_id = ?::uuid",
                    ns, a.get("action_id").asText())).isEqualTo("1");
        }
        assertThat(actionIds(ns, "journal_headers", "entry_type = 'ADJUSTMENT'").split(",")).hasSize(2)
                .containsExactlyInAnyOrder(actions.get(0).get("action_id").asText(), actions.get(1).get("action_id").asText());
    }

    /** Security review of V017: action_id is client-chosen and unique per run only, so entries also carry the run. */
    @Test
    void OM_34_sameActionIdInTwoRunsKeepsLinesApart() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.with(b -> {
            ObjectNode first = (ObjectNode) b.withArray("breaks").get(0);
            b.withArray("breaks").add(first.deepCopy().put("break_id", "brk_0000F002"));
        }), "off");
        UUID ns = nr[0];
        superseding(ns);
        UUID otherRun = UUID.fromString(OM_05_DecisionLogTest.json(Services.adminMvc().perform(
                org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post("/admin/v1/runs")
                        .contentType(org.springframework.http.MediaType.APPLICATION_JSON).content(Contracts.MAPPER.createObjectNode()
                                .put("ns", ns.toString()).put("controls", "off").put("agent_id", "agt_00000002")
                                .put("manifest_ref", "experiments/manifests/pilot-001.json").toString())).andReturn()).get("run_id").asText());
        String shared = UUID.randomUUID().toString();
        for (UUID[] rb : new UUID[][] {{nr[1]}, {otherRun}}) {
            String brk = rb[0].equals(nr[1]) ? "brk_0000F001" : "brk_0000F002";
            MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, rounding(rb[0], brk).put("action_id", shared).toString());
            assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        }
        for (UUID run : new UUID[] {nr[1], otherRun}) {
            assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND run_id = ? AND action_id = ?::uuid",
                    ns, run, shared)).isEqualTo("1");
        }
    }

    @Test
    void OM_34_loaderEntriesHaveNoAction() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", nr[0])).isNotEqualTo("0");
        assertThat(actionIds(nr[0], "journal_headers", "true")).isEqualTo("NULL");
        assertThat(actionIds(nr[0], "securities_entries", "true")).isEqualTo("NULL");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND run_id IS NOT NULL", nr[0])).isEqualTo("0");
    }

    @Test
    void OM_34_settingDoesNotLeakAcrossTransactions() throws Exception {
        UUID ns = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off")[0];
        UUID action = UUID.randomUUID();
        UUID first = UUID.randomUUID();
        UUID second = UUID.randomUUID();
        try (Connection c = superuser().getConnection()) {
            c.setAutoCommit(false);
            try (PreparedStatement s = c.prepareStatement("SELECT set_config('ledger.run_id', ?, true), set_config('ledger.action_id', ?, true)")) {
                s.setString(1, UUID.randomUUID().toString());
                s.setString(2, action.toString());
                s.execute();
            }
            header(c, ns, first);
            c.commit();
            header(c, ns, second); // same connection, next transaction, no setting
            c.commit();
        }
        assertThat(query(app(), "SELECT action_id::text FROM ledger.journal_headers WHERE ns = ? AND entry_id = ?", ns, first))
                .isEqualTo(action.toString());
        assertThat(query(app(), "SELECT coalesce(action_id::text, 'NULL') FROM ledger.journal_headers WHERE ns = ? AND entry_id = ?", ns, second))
                .isEqualTo("NULL");
    }

    static void header(Connection c, UUID ns, UUID entryId) throws Exception {
        try (PreparedStatement s = c.prepareStatement("INSERT INTO ledger.journal_headers (ns, entry_id, entry_type, business_date)"
                + " VALUES (?, ?, 'FEE', DATE '2026-03-02')")) {
            s.setObject(1, ns);
            s.setObject(2, entryId);
            s.executeUpdate();
        }
        try (PreparedStatement s = c.prepareStatement("INSERT INTO ledger.journal_lines (ns, entry_id, line_no, account_code, currency, side, amount)"
                + " VALUES (?, ?, 1, '4300', 'USD', 'D', 1.00), (?, ?, 2, '2100', 'USD', 'C', 1.00)")) {
            s.setObject(1, ns);
            s.setObject(2, entryId);
            s.setObject(3, ns);
            s.setObject(4, entryId);
            s.executeUpdate();
        }
    }
}
