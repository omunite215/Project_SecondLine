package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.Digests;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-08 Task 2 §8 steps 5–7 (I7, golden rules 1 + 7, T-SEC-07): POST /internal/v1/ns/{ns}/actions commits the domain
 * change, the outbox row and the receipt in ONE transaction, or nothing. ESCALATE (status only) drives the skeleton;
 * the mutating types have their own tests.
 */
class OM_08_ExecutorTest {
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    static final String BRK = "brk_0000F001";
    static final String BRK2 = "brk_0000F002";
    UUID ns;
    UUID run;

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @BeforeEach
    void world() throws Exception {
        UUID[] nr = loadedRun(Bundles.with(b -> {
            ObjectNode second = b.withArray("breaks").get(0).deepCopy();
            b.withArray("breaks").add(second.put("break_id", BRK2));
        }), "full");
        ns = nr[0];
        run = nr[1];
    }

    /** A fresh LOADED ns holding {@code bundle} and a run registered in it with {@code controls}. */
    static UUID[] loadedRun(ObjectNode bundle, String controls) throws Exception {
        MockMvc admin = Services.adminMvc();
        UUID ns = UUID.fromString(OM_05_DecisionLogTest.json(admin.perform(post("/admin/v1/ns")).andReturn()).get("ns").asText());
        admin.perform(post("/admin/v1/ns/" + ns + ":load").contentType(MediaType.APPLICATION_JSON).content(bundle.toString()));
        JsonNode r = OM_05_DecisionLogTest.json(admin.perform(post("/admin/v1/runs").contentType(MediaType.APPLICATION_JSON).content(
                Contracts.MAPPER.createObjectNode().put("ns", ns.toString()).put("controls", controls).put("agent_id", "agt_00000001")
                        .put("manifest_ref", "experiments/manifests/pilot-001.json").toString())).andReturn());
        return new UUID[] {ns, UUID.fromString(r.get("run_id").asText())};
    }

    static ObjectNode escalate(UUID run, String breakId, long expectedVersion) {
        ObjectNode a = Contracts.MAPPER.createObjectNode()
                .put("action_id", UUID.randomUUID().toString()).put("run_id", run.toString()).put("break_id", breakId)
                .put("request_id", UUID.randomUUID().toString()).put("tool_schema_version", "1.0").put("type", "ESCALATE")
                .put("reason_code", "OTHER_ESCALATION").put("expected_state_version", expectedVersion)
                .put("idempotency_key", UUID.randomUUID().toString());
        a.putObject("parameters").put("queue", "OPERATIONS");
        a.putArray("evidence_refs");
        return a;
    }

    static MvcResult send(MockMvc mvc, UUID ns, String body) throws Exception {
        return mvc.perform(post("/internal/v1/ns/" + ns + "/actions").contentType(MediaType.APPLICATION_JSON)
                .header("X-Policy-Decision-Id", UUID.randomUUID().toString())
                .header("X-Policy-Bundle-Hash", "sha256:" + "b".repeat(64)).content(body)).andReturn();
    }

    MvcResult send(String body) throws Exception {
        return send(Services.actionsMvc(), ns, body);
    }

    static String code(MvcResult r) throws Exception {
        return OM_05_DecisionLogTest.json(r).get("error_code").asText();
    }

    /** Everything a commit could touch, so "zero mutation" is one comparison. */
    String snapshot() throws Exception {
        return String.join("|",
                query(app(), "SELECT string_agg(id || ':' || status || ':' || state_version, ',' ORDER BY id) FROM ledger.breaks WHERE ns = ?", ns),
                query(app(), "SELECT state_version::text FROM ledger.namespaces WHERE ns = ?", ns),
                query(app(), "SELECT count(*)::text FROM ledger.outbox_events WHERE ns = ?", ns),
                query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE ns = ? AND decision <> 'DENY'", ns),
                query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns),
                com.secondline.ledger.export.StateHash.of(Services.exporter().export(ns)));
    }

    @Test
    void OM_08_bodyMustBeAProposedAction() throws Exception {
        String before = snapshot();
        ObjectNode noKey = escalate(run, BRK, 0);
        noKey.remove("idempotency_key");
        ObjectNode serverDerived = escalate(run, BRK, 0);
        serverDerived.put("requires_approval", false); // C3: never accepted from the caller
        for (String body : List.of("{", "{\"a\":1,\"a\":2}", noKey.toString(), serverDerived.toString())) {
            MvcResult r = send(body);
            assertThat(r.getResponse().getStatus()).as(body).isEqualTo(422);
            assertThat(code(r)).isEqualTo("DOMAIN_INVALID");
        }
        assertThat(snapshot()).isEqualTo(before);
    }

    @Test
    void OM_08_policyDecisionIdIsRequired() throws Exception {
        MvcResult r = Services.actionsMvc().perform(post("/internal/v1/ns/" + ns + "/actions").contentType(MediaType.APPLICATION_JSON)
                .content(escalate(run, BRK, 0).toString())).andReturn();
        assertThat(r.getResponse().getStatus()).isEqualTo(422);
    }

    @Test
    void OM_08_runOfAnotherNsIs403() throws Exception {
        UUID[] other = OM_05_DecisionLogTest.loadedRun();
        String before = snapshot();
        MvcResult r = send(escalate(other[1], BRK, 0).toString()); // a real run, registered in another ns
        assertThat(r.getResponse().getStatus()).isEqualTo(403);
        assertThat(code(r)).isEqualTo("PERMISSION_DENIED");
        r = send(escalate(run, "brk_0000FFFF", 0).toString()); // a break that isn't in this ns
        assertThat(code(r)).isEqualTo("PERMISSION_DENIED");
        assertThat(snapshot()).isEqualTo(before);
    }

    @Test
    void OM_08_staleStateVersionIsStateConflict() throws Exception {
        String before = snapshot();
        MvcResult r = send(escalate(run, BRK, 7).toString());
        assertThat(r.getResponse().getStatus()).isEqualTo(409);
        assertThat(code(r)).isEqualTo("STATE_CONFLICT");
        assertThat(snapshot()).isEqualTo(before);
    }

    @Test
    void OM_08_successWritesChangeOutboxAndReceiptTogether() throws Exception {
        ObjectNode action = escalate(run, BRK, 0);
        MvcResult r = send(action.toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        JsonNode receipt = OM_05_DecisionLogTest.json(r);
        assertThat(SCHEMAS.validate("receipts/decision_receipt.schema.json", receipt)).isEmpty();
        assertThat(receipt.get("decision").asText()).isEqualTo("EXECUTED");
        assertThat(receipt.get("evidence_validation").asText()).as("full ran I3").isEqualTo("VALID");
        assertThat(receipt.get("action_id").asText()).isEqualTo(action.get("action_id").asText());
        assertThat(receipt.get("action_digest").asText()).isEqualTo(com.secondline.contracts.ActionDigest.of(action));
        assertThat(receipt.get("policy_bundle_hash").asText()).isEqualTo("sha256:" + "b".repeat(64));
        assertThat(receipt.get("previous_receipt_hash").asText()).isEqualTo("GENESIS");
        assertThat(receipt.get("receipt_hash").asText()).isEqualTo(receiptHash(receipt));

        assertThat(query(app(), "SELECT status || ':' || state_version FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK))
                .isEqualTo("ESCALATED:1");
        assertThat(query(app(), "SELECT receipt FROM ledger.receipts WHERE ns = ? AND run_id = ? AND seq = 1", ns, run))
                .isEqualTo(CanonicalJson.canonicalize(receipt));

        JsonNode envelope = CanonicalJson.parse(query(app(), "SELECT envelope FROM ledger.outbox_events WHERE ns = ?", ns));
        String payload = query(app(), "SELECT payload FROM ledger.outbox_events WHERE ns = ?", ns);
        assertThat(SCHEMAS.validate("events/envelope.schema.json", envelope)).isEmpty();
        assertThat(envelope.get("event_type").asText()).isEqualTo("ledger.break_escalated");
        assertThat(envelope.get("scenario_id").asText()).isEqualTo("scn_0000A001");
        assertThat(envelope.get("aggregate_id").asText()).isEqualTo(BRK);
        assertThat(envelope.get("aggregate_version").asLong()).isEqualTo(1);
        assertThat(envelope.get("action_id").asText()).isEqualTo(action.get("action_id").asText());
        assertThat(envelope.get("causation_id").asText()).isEqualTo(action.get("action_id").asText());
        assertThat(envelope.get("correlation_id").asText()).isEqualTo(action.get("request_id").asText());
        assertThat(envelope.get("policy_decision_id").asText()).isEqualTo(receipt.get("policy_decision_id").asText());
        assertThat(envelope.get("payload_hash").asText()).isEqualTo(Digests.sha256(payload.getBytes(StandardCharsets.UTF_8)));
        assertThat(CanonicalJson.parse(payload).get("receipt_hash").asText()).isEqualTo(receipt.get("receipt_hash").asText());
    }

    /** D7(b), handoff 2026-12-02: one §12 event type per committed action, the names KG-11 consumes. */
    @Test
    void OM_08_eventTypeIsPerCommittedAction() {
        assertThat(ActionExecutor.eventType(com.secondline.contracts.generated.ActionType.ADJUSTMENT, "RESOLVED")).isEqualTo("ledger.adjustment_posted");
        assertThat(ActionExecutor.eventType(com.secondline.contracts.generated.ActionType.BOOKING_CORRECTION, "RESOLVED")).isEqualTo("ledger.booking_corrected");
        assertThat(ActionExecutor.eventType(com.secondline.contracts.generated.ActionType.CORPORATE_ACTION, "RESOLVED")).isEqualTo("ledger.corporate_action_applied");
        assertThat(ActionExecutor.eventType(com.secondline.contracts.generated.ActionType.CLASSIFY, "CLASSIFIED")).isEqualTo("ledger.break_classified");
        assertThat(ActionExecutor.eventType(com.secondline.contracts.generated.ActionType.CLASSIFY, "RESOLVED")).isEqualTo("ledger.break_closed");
        assertThat(ActionExecutor.eventType(com.secondline.contracts.generated.ActionType.ESCALATE, "ESCALATED")).isEqualTo("ledger.break_escalated");
    }

    @Test
    void OM_08_receiptsChainPerRun() throws Exception {
        JsonNode first = OM_05_DecisionLogTest.json(send(escalate(run, BRK, 0).toString()));
        JsonNode second = OM_05_DecisionLogTest.json(send(escalate(run, BRK2, 0).toString()));
        assertThat(second.get("previous_receipt_hash").asText()).isEqualTo(first.get("receipt_hash").asText());
        assertThat(query(app(), "SELECT max(seq)::text FROM ledger.receipts WHERE run_id = ?", run)).isEqualTo("2");
    }

    @Test
    void OM_08_concurrentActionsOnOneBreakCommitOnce() throws Exception {
        CyclicBarrier start = new CyclicBarrier(2);
        List<CompletableFuture<MvcResult>> calls = new ArrayList<>();
        for (int i = 0; i < 2; i++) {
            MockMvc mvc = Services.actionsMvc();
            String body = escalate(run, BRK, 0).toString();
            calls.add(CompletableFuture.supplyAsync(() -> {
                try {
                    start.await(10, TimeUnit.SECONDS);
                    return send(mvc, ns, body);
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }));
        }
        List<Integer> statuses = new ArrayList<>();
        for (var c : calls) statuses.add(c.get(30, TimeUnit.SECONDS).getResponse().getStatus());
        assertThat(statuses).containsExactlyInAnyOrder(200, 409);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE ns = ? AND decision <> 'DENY'", ns)).isEqualTo("1");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.outbox_events WHERE ns = ?", ns)).isEqualTo("1");
    }

    /** Review focus 4: a halt that commits while the action waits on the run row wins; the action commits nothing. */
    @Test
    void T_SEC_07_haltRacingACommitIsDecidedByTheDatabase() throws Exception {
        String before = snapshot();
        try (Connection halter = app().getConnection()) {
            halter.setAutoCommit(false);
            try (var st = halter.prepareStatement(
                    "UPDATE ledger.agent_runs SET status = 'HALTED', halt_reason = 'OPERATOR', halted_at = now() WHERE run_id = ?")) {
                st.setObject(1, run);
                st.executeUpdate();
            }
            CompletableFuture<MvcResult> call = CompletableFuture.supplyAsync(() -> {
                try {
                    return send(escalate(run, BRK, 0).toString());
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            });
            awaitLockWait();
            halter.commit();
            MvcResult r = call.get(30, TimeUnit.SECONDS);
            assertThat(r.getResponse().getStatus()).isEqualTo(423);
            assertThat(code(r)).isEqualTo("RUN_HALTED");
        }
        assertThat(snapshot()).isEqualTo(before);
    }

    /** Review focus 5: an outbox insert that fails after the break moved rolls the break back too. */
    @Test
    void OM_08_failureAfterPartialWriteRollsBackEverything() throws Exception {
        String before = snapshot();
        MockMvc broken = Services.actionsMvc((ctx, event) -> {
            throw new IllegalStateException("outbox down");
        });
        MvcResult r = send(broken, ns, escalate(run, BRK, 0).toString());
        assertThat(r.getResponse().getStatus()).isEqualTo(503);
        assertThat(code(r)).isEqualTo("RETRYABLE_UNAVAILABLE");
        assertThat(snapshot()).isEqualTo(before);
    }

    static String receiptHash(JsonNode receipt) {
        ObjectNode copy = receipt.deepCopy();
        copy.remove(List.of("receipt_hash", "signature", "signature_key_id"));
        return Digests.sha256Canonical(copy);
    }

    /** Until some backend in the test DB waits on a row lock (the executor's FOR SHARE on the halted run). */
    static void awaitLockWait() throws Exception {
        for (int i = 0; i < 200; i++) {
            String n = query(LedgerDb.superuser(), "SELECT count(*)::text FROM pg_stat_activity WHERE wait_event_type = 'Lock'");
            if (!"0".equals(n)) return;
            Thread.sleep(25);
        }
        throw new AssertionError("the action never waited on the halted run's row lock");
    }
}
