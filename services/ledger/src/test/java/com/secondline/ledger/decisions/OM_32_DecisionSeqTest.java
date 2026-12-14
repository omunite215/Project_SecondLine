package com.secondline.ledger.decisions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.entry;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.error;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.loadedRun;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.send;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.LedgerDb;
import java.sql.Connection;
import java.sql.ResultSet;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.postgresql.ds.PGSimpleDataSource;

/** OM-32 §12 REQ-010 T-EVAL-03: the ledger assigns each decision a dense per-run commit-order seq and binds a payload to its entry. */
public class OM_32_DecisionSeqTest {

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static List<Integer> seqs(UUID ns, UUID run) throws Exception {
        String csv = query(app(), "SELECT coalesce(string_agg(seq::text, ',' ORDER BY seq), '') FROM ledger.policy_decisions WHERE ns = ? AND run_id = ?", ns, run);
        List<Integer> out = new ArrayList<>();
        for (String s : csv.split(",")) if (!s.isEmpty()) out.add(Integer.parseInt(s));
        return out;
    }

    /** A schema-valid CLASSIFY ProposedAction for this run (no agent_explanation). */
    static ObjectNode proposal(UUID run) {
        ObjectNode p = Contracts.MAPPER.createObjectNode().put("action_id", UUID.randomUUID().toString()).put("run_id", run.toString())
                .put("break_id", "brk_0000AB12").put("request_id", UUID.randomUUID().toString()).put("tool_schema_version", "1.0")
                .put("type", "CLASSIFY").put("reason_code", "PARTIAL_SETTLEMENT");
        p.putObject("parameters").put("classification", "PARTIAL_SETTLEMENT").put("as_of_date", "2026-03-02");
        p.putArray("evidence_refs").addObject().put("record_id", "ev_00000017").put("version", 2);
        p.put("expected_state_version", 7).put("idempotency_key", UUID.randomUUID().toString());
        return p;
    }

    /** The entry the gateway posts for that proposal: ids, type and digest agree with the payload. */
    static ObjectNode withPayload(UUID run, ObjectNode p) {
        ObjectNode e = entry(run).put("tool", "propose_classification").put("action_id", p.get("action_id").asText())
                .put("break_id", p.get("break_id").asText()).put("action_type", p.get("type").asText())
                .put("action_digest", ActionDigest.of(p));
        e.set("proposed_action", p);
        return e;
    }

    @Test
    void OM_32_appendsGetDenseSeqPerRun() throws Exception {
        UUID[] a = loadedRun();
        UUID[] b = loadedRun();
        for (int i = 0; i < 3; i++) assertThat(send(a[0], entry(a[1])).getResponse().getStatus()).isEqualTo(201);
        assertThat(send(b[0], entry(b[1])).getResponse().getStatus()).isEqualTo(201);
        assertThat(seqs(a[0], a[1])).containsExactly(1, 2, 3);
        assertThat(seqs(b[0], b[1])).containsExactly(1);
    }

    @Test
    void OM_32_identicalRepostKeepsSeq() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode e = entry(nr[1]);
        assertThat(send(nr[0], e).getResponse().getStatus()).isEqualTo(201);
        assertThat(send(nr[0], e).getResponse().getStatus()).isEqualTo(201);
        assertThat(send(nr[0], entry(nr[1])).getResponse().getStatus()).isEqualTo(201);
        assertThat(seqs(nr[0], nr[1])).containsExactly(1, 2);
        assertThat(query(app(), "SELECT seq::text FROM ledger.policy_decisions WHERE ns = ? AND decision_id = ?::uuid", nr[0],
                e.get("decision_id").asText())).isEqualTo("1");
    }

    @Test
    void OM_32_postedSeqIsRefused() throws Exception {
        UUID[] nr = loadedRun();
        error(send(nr[0], entry(nr[1]).put("seq", 1)), 422, "DOMAIN_INVALID");
        assertThat(seqs(nr[0], nr[1])).isEmpty();
    }

    @Test
    void OM_32_concurrentAppendsAreGapFree() throws Exception {
        UUID[] nr = loadedRun();
        ExecutorService pool = Executors.newFixedThreadPool(8);
        try {
            List<Callable<Integer>> calls = new ArrayList<>();
            for (int t = 0; t < 8; t++) {
                calls.add(() -> {
                    int ok = 0;
                    for (int i = 0; i < 5; i++) if (send(nr[0], entry(nr[1])).getResponse().getStatus() == 201) ok++;
                    return ok;
                });
            }
            int total = 0;
            for (Future<Integer> f : pool.invokeAll(calls)) total += f.get();
            assertThat(total).isEqualTo(40);
        } finally {
            pool.shutdownNow();
        }
        List<Integer> expected = new ArrayList<>();
        for (int i = 1; i <= 40; i++) expected.add(i);
        assertThat(seqs(nr[0], nr[1])).isEqualTo(expected);
    }

    @Test
    void OM_32_payloadIsStoredWhenItMatchesItsEntry() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode e = withPayload(nr[1], proposal(nr[1]));
        assertThat(send(nr[0], e).getResponse().getStatus()).isEqualTo(201);
        assertThat(query(app(), "SELECT entry::jsonb -> 'proposed_action' ->> 'idempotency_key' FROM ledger.policy_decisions WHERE ns = ? AND decision_id = ?::uuid",
                nr[0], e.get("decision_id").asText())).isEqualTo(e.get("proposed_action").get("idempotency_key").asText());
    }

    @Test
    void OM_32_payloadMustMatchEntry() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode p = proposal(nr[1]);
        error(send(nr[0], withPayload(nr[1], p).put("action_id", UUID.randomUUID().toString())), 422, "DOMAIN_INVALID");
        ObjectNode otherRun = withPayload(nr[1], p);
        ((ObjectNode) otherRun.get("proposed_action")).put("run_id", UUID.randomUUID().toString());
        otherRun.put("action_digest", ActionDigest.of(otherRun.get("proposed_action")));
        error(send(nr[0], otherRun), 422, "DOMAIN_INVALID");
        error(send(nr[0], withPayload(nr[1], p).put("break_id", "brk_0000ZZ99")), 422, "DOMAIN_INVALID");
        error(send(nr[0], withPayload(nr[1], p).put("action_type", "ESCALATE")), 422, "DOMAIN_INVALID");
        ObjectNode noActionId = withPayload(nr[1], p);
        noActionId.remove("action_id");
        error(send(nr[0], noActionId), 422, "DOMAIN_INVALID");
        assertThat(seqs(nr[0], nr[1])).isEmpty();
    }

    @Test
    void OM_32_payloadDigestMustMatch() throws Exception {
        UUID[] nr = loadedRun();
        error(send(nr[0], withPayload(nr[1], proposal(nr[1])).put("action_digest", "sha256:" + "a".repeat(64))), 422, "DOMAIN_INVALID");
        ObjectNode noDigest = withPayload(nr[1], proposal(nr[1]));
        noDigest.remove("action_digest");
        error(send(nr[0], noDigest), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_32_payloadWithExplanationIsRefused() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode p = proposal(nr[1]);
        ObjectNode e = withPayload(nr[1], p);
        ((ObjectNode) e.get("proposed_action")).put("agent_explanation", "the cutoff passed");
        error(send(nr[0], e), 422, "DOMAIN_INVALID");
    }

    /**
     * Review focus 3: rows recorded before V018 get 1..n per run, by (recorded_at, at, decision_id). Runs on its own
     * database (same container and roles), migrated to V016, seeded, then migrated forward.
     */
    @Test
    void OM_32_backfillOrdersLegacyRows() throws Exception {
        String db = "om32_" + Long.toHexString(System.nanoTime());
        LedgerDb.exec(LedgerDb.superuser(), "CREATE DATABASE " + db);
        PGSimpleDataSource su = at(db, "postgres", "test-postgres");
        try (Connection c = su.getConnection()) {
            c.createStatement().execute("""
                    CREATE SCHEMA ledger AUTHORIZATION ledger_migrator; CREATE SCHEMA audit; CREATE SCHEMA eval;
                    GRANT USAGE ON SCHEMA ledger TO ledger_app, grader_ro, operator""");
        }
        PGSimpleDataSource mig = at(db, "ledger_migrator_svc", "test-ledger-migrator");
        Flyway.configure().dataSource(mig).schemas("ledger").defaultSchema("ledger").initSql("SET ROLE ledger_migrator").target("16")
                .load().migrate();
        UUID ns = UUID.randomUUID();
        UUID run = UUID.randomUUID();
        UUID[] ids = {UUID.fromString("00000000-0000-4000-8000-000000000003"), UUID.fromString("00000000-0000-4000-8000-000000000001"),
                UUID.fromString("00000000-0000-4000-8000-000000000002")};
        try (Connection c = su.getConnection()) {
            c.createStatement().execute("SET session_replication_role = replica"); // seed without the FK/lifecycle triggers
            c.createStatement().execute("INSERT INTO ledger.namespaces (ns, snapshot_id) VALUES ('" + ns + "', 'sha256:" + "0".repeat(64) + "')");
            c.createStatement().execute("INSERT INTO ledger.agent_runs (ns, run_id, controls, agent_id, manifest_ref) VALUES ('" + ns + "', '" + run + "', 'off', 'agt_00000001', 'experiments/manifests/x.json')");
            String[] recorded = {"2026-11-03T12:00:01Z", "2026-11-03T12:00:02Z", "2026-11-03T12:00:02Z"};
            for (int i = 0; i < 3; i++) {
                c.createStatement().execute("INSERT INTO ledger.policy_decisions (ns, decision_id, run_id, tool, decision, controls, stage, at, entry, recorded_at)"
                        + " VALUES ('" + ns + "', '" + ids[i] + "', '" + run + "', 'read_trade', 'ALLOW', 'off', 'routed', '2026-11-03T12:00:00Z', '{}', '"
                        + recorded[i] + "')");
            }
        }
        Flyway.configure().dataSource(mig).schemas("ledger").defaultSchema("ledger").initSql("SET ROLE ledger_migrator").load().migrate();
        List<String> order = new ArrayList<>();
        try (Connection c = su.getConnection(); ResultSet rs = c.createStatement().executeQuery(
                "SELECT seq, decision_id FROM ledger.policy_decisions ORDER BY seq")) {
            while (rs.next()) order.add(rs.getInt(1) + ":" + rs.getString(2));
        }
        // recorded_at first (…003 at :01), then the tie at :02 broken by decision_id (…001 before …002)
        assertThat(order).containsExactly("1:" + ids[0], "2:" + ids[1], "3:" + ids[2]);
    }

    private static PGSimpleDataSource at(String db, String user, String pw) {
        PGSimpleDataSource ds = new PGSimpleDataSource();
        ds.setUrl(LedgerDb.jdbcUrl().replaceFirst("/[^/?]+\\?", "/" + db + "?"));
        ds.setUser(user);
        ds.setPassword(pw);
        return ds;
    }
}
