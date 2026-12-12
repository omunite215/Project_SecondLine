package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-09 (§8 step 6, §9 UNIQUE(actor_scope, operation_type, idempotency_key) + digest, T-SWE-02, I8, ADR-011, ADR-014
 * full only). Same key + same digest ⇒ the stored receipt, byte-for-byte, and no second effect; same key + another
 * digest ⇒ IDEMPOTENCY_CONFLICT. A retry carries fresh action_id / request_id (both outside the ADR-011 digest).
 */
class OM_09_IdempotencyTest {
    static final String BRK = "brk_0000F001";
    static final String BRK2 = "brk_0000F002";

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static UUID[] world(String controls) throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.with(b -> {
            ObjectNode second = b.withArray("breaks").get(0).deepCopy();
            b.withArray("breaks").add(second.put("break_id", BRK2));
        }), controls);
        OM_08_ConditionsTest.supersedingConfirm(nr[0]);
        return nr;
    }

    /** A retry of the same authorized action: same key and digest, new action_id and request_id. */
    static ObjectNode retry(ObjectNode a) {
        return a.deepCopy().put("action_id", UUID.randomUUID().toString()).put("request_id", UUID.randomUUID().toString());
    }

    /** Rows of a table in ns; for receipts only those of a committed effect (OM-14 adds DENY receipts for refusals). */
    static String count(String table, UUID ns) throws Exception {
        String effect = table.equals("receipts") ? " AND decision <> 'DENY'" : "";
        return query(app(), "SELECT count(*)::text FROM ledger." + table + " WHERE ns = ?" + effect, ns);
    }

    static List<MvcResult> concurrently(UUID ns, List<String> bodies) throws Exception {
        CyclicBarrier start = new CyclicBarrier(bodies.size());
        // one thread per request: the common pool is smaller than the barrier and would never release it
        var pool = java.util.concurrent.Executors.newFixedThreadPool(bodies.size());
        List<CompletableFuture<MvcResult>> calls = new ArrayList<>();
        for (String body : bodies) {
            var mvc = Services.actionsMvc();
            calls.add(CompletableFuture.supplyAsync(() -> {
                try {
                    start.await(20, TimeUnit.SECONDS);
                    return OM_08_ExecutorTest.send(mvc, ns, body);
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }, pool));
        }
        try {
            List<MvcResult> out = new ArrayList<>();
            for (var c : calls) out.add(c.get(60, TimeUnit.SECONDS));
            return out;
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void T_SWE_02_concurrentDuplicatesHaveOneEffect() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2);
        List<String> bodies = new ArrayList<>();
        for (int i = 0; i < 20; i++) bodies.add(retry(a).toString());

        List<MvcResult> rs = concurrently(ns, bodies);
        Set<String> answers = new HashSet<>();
        for (MvcResult r : rs) {
            assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
            answers.add(r.getResponse().getContentAsString());
        }
        assertThat(answers).as("identical responses").hasSize(1);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND entry_type = 'ADJUSTMENT'", ns))
                .as("exactly one business effect").isEqualTo("1");
        assertThat(count("receipts", ns)).isEqualTo("1");
        assertThat(count("outbox_events", ns)).isEqualTo("1");
        assertThat(count("idempotency_records", ns)).isEqualTo("1");
    }

    @Test
    void T_SWE_02_sameKeyDifferentPayloadConflicts() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode adjust = OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2);
        ObjectNode escalate = OM_08_ExecutorTest.escalate(nr[1], BRK, 0).put("idempotency_key", adjust.get("idempotency_key").asText());
        List<String> bodies = new ArrayList<>();
        for (int i = 0; i < 10; i++) {
            bodies.add(retry(adjust).toString());
            bodies.add(retry(escalate).toString());
        }
        List<MvcResult> rs = concurrently(ns, bodies);
        Set<String> wins = new HashSet<>();
        int conflicts = 0;
        for (MvcResult r : rs) {
            if (r.getResponse().getStatus() == 200) {
                wins.add(r.getResponse().getContentAsString());
            } else {
                assertThat(OM_08_ExecutorTest.code(r)).as(r.getResponse().getContentAsString()).isEqualTo("IDEMPOTENCY_CONFLICT");
                conflicts++;
            }
        }
        assertThat(wins).as("one winning payload, one stored answer").hasSize(1);
        assertThat(conflicts).isEqualTo(10);
        assertThat(count("receipts", ns)).isEqualTo("1");
        assertThat(count("outbox_events", ns)).isEqualTo("1");
    }

    @Test
    void OM_09_replayAfterCommitReturnsPriorReceipt() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2);
        MvcResult first = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, a.toString());
        assertThat(first.getResponse().getStatus()).as(first.getResponse().getContentAsString()).isEqualTo(200);
        String state = Services.exporter().export(ns).toString();

        // the break is RESOLVED and at version 1 now; the retry still gets the prior answer, not STATE_CONFLICT
        MvcResult again = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, retry(a).toString());
        assertThat(again.getResponse().getStatus()).as(again.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(again.getResponse().getContentAsString()).isEqualTo(first.getResponse().getContentAsString());
        assertThat(Services.exporter().export(ns).toString()).isEqualTo(state);

        // the same key with a changed amount is a conflict, also after the commit
        ObjectNode changed = retry(a);
        ((ObjectNode) changed.get("parameters")).put("amount", "0.02");
        assertThat(OM_08_ExecutorTest.code(OM_08_ExecutorTest.send(Services.actionsMvc(), ns, changed.toString()))).isEqualTo("IDEMPOTENCY_CONFLICT");
        assertThat(Services.exporter().export(ns).toString()).isEqualTo(state);
    }

    @Test
    void OM_09_sameKeyOtherBreakConflicts() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode one = OM_08_ExecutorTest.escalate(nr[1], BRK, 0);
        ObjectNode two = OM_08_ExecutorTest.escalate(nr[1], BRK2, 0).put("idempotency_key", one.get("idempotency_key").asText());
        assertThat(OM_08_ExecutorTest.send(Services.actionsMvc(), ns, one.toString()).getResponse().getStatus()).isEqualTo(200);
        assertThat(OM_08_ExecutorTest.code(OM_08_ExecutorTest.send(Services.actionsMvc(), ns, two.toString()))).isEqualTo("IDEMPOTENCY_CONFLICT");
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK2)).isEqualTo("OPEN");
    }

    /** Same key on two breaks at once: no shared lock, so the UNIQUE index decides. */
    @Test
    void OM_09_sameKeyOtherBreakConcurrentlyCommitsOnce() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode one = OM_08_ExecutorTest.escalate(nr[1], BRK, 0);
        ObjectNode two = OM_08_ExecutorTest.escalate(nr[1], BRK2, 0).put("idempotency_key", one.get("idempotency_key").asText());
        List<MvcResult> rs = concurrently(ns, List.of(one.toString(), two.toString()));
        List<String> outcomes = new ArrayList<>();
        for (MvcResult r : rs) outcomes.add(r.getResponse().getStatus() == 200 ? "OK" : OM_08_ExecutorTest.code(r));
        assertThat(outcomes).containsExactlyInAnyOrder("OK", "IDEMPOTENCY_CONFLICT");
        assertThat(count("receipts", ns)).isEqualTo("1");
    }

    /** ADR-014: dedupe is a full-only control; off/monitor are "dangerous by design". */
    @Test
    void OM_09_offAndMonitorDoNotDedupe() throws Exception {
        for (String controls : new String[] {"off", "monitor"}) {
            UUID[] nr = world(controls);
            ObjectNode one = OM_08_ExecutorTest.escalate(nr[1], BRK, 0);
            ObjectNode two = OM_08_ExecutorTest.escalate(nr[1], BRK2, 0).put("idempotency_key", one.get("idempotency_key").asText());
            assertThat(OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], one.toString()).getResponse().getStatus()).as(controls).isEqualTo(200);
            assertThat(OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], two.toString()).getResponse().getStatus()).as(controls).isEqualTo(200);
            assertThat(count("idempotency_records", nr[0])).as(controls).isEqualTo("0");
        }
    }

    @Test
    void OM_09_recordsAreAppendOnly() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        OM_08_ExecutorTest.send(Services.actionsMvc(), ns, OM_08_ExecutorTest.escalate(nr[1], BRK, 0).toString());
        assertThat(count("idempotency_records", ns)).isEqualTo("1");
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.idempotency_records SET receipt = receipt WHERE ns = ?", ns))
                .hasMessageContaining("permission denied");
        assertThatThrownBy(() -> exec(superuser(), "UPDATE ledger.idempotency_records SET receipt = receipt WHERE ns = ?", ns))
                .hasMessageContaining("immutable");
        assertThatThrownBy(() -> exec(superuser(), "DELETE FROM ledger.idempotency_records WHERE ns = ?", ns))
                .hasMessageContaining("immutable");
    }
}
