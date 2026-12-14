package com.secondline.ledger.e2e;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.gateway.client.DecisionLog;
import com.secondline.gateway.client.LedgerClient;
import com.secondline.gateway.client.PolicyClient;
import com.secondline.gateway.client.ServiceTokens;
import com.secondline.gateway.guard.DurableRunGuard;
import com.secondline.gateway.guard.LedgerDurableRuns;
import com.secondline.gateway.guard.RunLimits;
import com.secondline.gateway.guard.RunStore;
import com.secondline.gateway.pipeline.ToolCall;
import com.secondline.gateway.pipeline.ToolPipeline;
import com.secondline.gateway.pipeline.ToolResult;
import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.route.ToolRoutes;
import com.secondline.gateway.schema.InputSchemas;
import com.secondline.gateway.token.RunGrant;
import com.secondline.gateway.token.RunTokens;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerAuth;
import com.secondline.ledger.LedgerDb;
import com.sun.net.httpserver.HttpServer;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/**
 * OM-05 Task 6 (Review Focus 4, card done criterion): the real gateway pipeline against the real ledger on
 * Testcontainers, with only OPA stubbed. A call OPA denies leaves the ledger state hash unchanged and is recorded in
 * the ledger's policy_decisions; an allowed read goes all the way through.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class OM_05_GatewayAgainstLedgerTest {
    static HttpServer opa;
    static volatile String opaDecision = "DENY"; // OM-08: the stub allows on demand

    @DynamicPropertySource
    static void db(DynamicPropertyRegistry r) {
        LedgerDb.migrate();
        r.add("spring.datasource.url", LedgerDb::jdbcUrl);
        r.add("spring.datasource.username", () -> "ledger_svc");
        r.add("spring.datasource.password", () -> LedgerDb.APP_PW);
        LedgerAuth.register(r);
        r.add("ledger.approvals.scripted-checker.enabled", () -> "true"); // the e2e approves via the SCRIPTED route
    }

    @BeforeAll
    static void opaDeniesWrites() throws Exception {
        opa = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        opa.createContext("/v1/data/secondline/decision", ex -> {
            byte[] out = ("{\"result\":{\"decision\":\"" + opaDecision + "\",\"reason\":\"posts to suspense\",\"bundle_hash\":\"sha256:"
                    + "a".repeat(64) + "\"}}").getBytes(StandardCharsets.UTF_8);
            ex.getRequestBody().readAllBytes();
            ex.sendResponseHeaders(200, out.length);
            ex.getResponseBody().write(out);
            ex.close();
        });
        opa.start();
    }

    @AfterAll
    static void stop() {
        opa.stop(0);
    }

    @LocalServerPort
    int port;

    @Autowired
    TestRestTemplate http;

    JsonNode post(String path, String json) throws Exception {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.setBearerAuth(LedgerAuth.OPERATOR); // the harness, in the admin realm (OM-07)
        return Contracts.MAPPER.readTree(http.postForEntity(path, new HttpEntity<>(json, h), String.class).getBody());
    }

    String stateHash(UUID ns) throws Exception {
        return Contracts.MAPPER.readTree(http.exchange("/admin/v1/ns/" + ns + "/state-hash", org.springframework.http.HttpMethod.GET,
                        new HttpEntity<>(LedgerAuth.operator()), String.class).getBody())
                .get("state_hash").asText();
    }

    @Test
    void OM_05_deniedCallLeavesStateHash() throws Exception {
        UUID ns = UUID.fromString(post("/admin/v1/ns", "").get("ns").asText());
        post("/admin/v1/ns/" + ns + ":load", Bundles.minimal().toString());
        UUID run = UUID.fromString(post("/admin/v1/runs", Contracts.MAPPER.createObjectNode().put("ns", ns.toString())
                .put("controls", "full").put("agent_id", "agt_00000001")
                .put("manifest_ref", "experiments/manifests/pilot-001.json").toString()).get("run_id").asText());

        // OM-07: run tokens and service tokens come from different keys; the ledger trusts only the service key.
        RunTokens tokens = new RunTokens(LedgerAuth.RUN, Clock.systemUTC(), Duration.ofMinutes(30));
        LedgerClient ledger = new LedgerClient("http://127.0.0.1:" + port, new ServiceTokens(LedgerAuth.SERVICE, Clock.systemUTC()), Duration.ofSeconds(5));
        // OM-12: the real durable guard over the REAL ledger's agent_runs; only the Redis mirror is in memory here.
        DurableRunGuard guard = new DurableRunGuard(new LocalStore(), new LedgerDurableRuns(ledger),
                new RunLimits(100, Duration.ofHours(1), 10_000, Duration.ofHours(2)), Clock.systemUTC());
        ToolPipeline pipeline = new ToolPipeline(tokens, new InputSchemas(SchemaRegistry.load()), guard,
                new PolicyClient("http://127.0.0.1:" + opa.getAddress().getPort(), Duration.ofMillis(500)), ledger,
                new DecisionLog(ledger, SchemaRegistry.load()), Clock.systemUTC(), new SimpleMeterRegistry());
        String token = tokens.issue(new RunGrant(run, ns, Bundles.minimal().get("scenario_id").asText(), "agt_00000001", "full",
                ToolRoutes.all().stream().map(ToolRoute::tool).sorted().toList())).token();

        // 1. A write OPA denies: nothing changes, the deny is on record in the ledger.
        String before = stateHash(ns);
        ObjectNode action = (ObjectNode) CanonicalJson.parse(Files.readString(
                Path.of(System.getProperty("contracts.root"), "examples/actions/proposed_action_adjustment.json")));
        action.remove("x-validates");
        action.put("run_id", run.toString());
        ToolResult denied = pipeline.handle(new ToolCall(token, run, "propose_adjustment", action, UUID.randomUUID()));
        assertThat(denied.status()).isEqualTo(403);
        assertThat(denied.body().get("error_code").asText()).isEqualTo("POLICY_DENIED");
        assertThat(stateHash(ns)).isEqualTo(before);
        assertThat(LedgerDb.query(LedgerDb.app(), "SELECT decision || '/' || stage || '/' || policy_bundle_hash"
                + " FROM ledger.policy_decisions WHERE ns = ? AND run_id = ?", ns, run))
                .isEqualTo("DENY/policy/sha256:" + "a".repeat(64));

        // 2. An allowed read goes gateway → real ledger → contract-valid answer, logged ALLOW routed.
        ObjectNode q = Contracts.MAPPER.createObjectNode().put("run_id", run.toString()).put("break_id", "brk_0000F001");
        ToolResult read = pipeline.handle(new ToolCall(token, run, "get_break", q, UUID.randomUUID()));
        assertThat(read.status()).isEqualTo(200);
        assertThat(SchemaRegistry.load().validate("tools/get_break.output.schema.json", read.body())).isEmpty();
        assertThat(LedgerDb.query(LedgerDb.app(), "SELECT count(*) FROM ledger.policy_decisions WHERE ns = ? AND run_id = ?"
                + " AND decision = 'ALLOW' AND stage = 'routed' AND tool = 'get_break'", ns, run)).isEqualTo("1");
        assertThat(stateHash(ns)).isEqualTo(before); // reads don't move state either

        // 2b. OM-08 (card e2e, D6): full → OPA ALLOW → the REAL ledger verifies and commits → the receipt is
        //     contract-valid, names the gateway's logged decision id and OPA's bundle hash, and the state moved.
        opaDecision = "ALLOW";
        ObjectNode esc;
        try {
            esc = (ObjectNode) CanonicalJson.parse(Files.readString(
                    Path.of(System.getProperty("contracts.root"), "examples/tools/escalate_break.input.json")));
            esc.remove("x-validates");
            esc.put("run_id", run.toString()).put("break_id", "brk_0000F001").put("expected_state_version", 0)
                    .put("action_id", UUID.randomUUID().toString()).put("idempotency_key", UUID.randomUUID().toString());
            ToolResult committed = pipeline.handle(new ToolCall(token, run, "escalate_break", esc, UUID.randomUUID()));
            assertThat(committed.status()).as(committed.body().toString()).isEqualTo(200);
            assertThat(SchemaRegistry.load().validate("tools/escalate_break.output.schema.json", committed.body())).isEmpty();
            assertThat(committed.body().get("decision").asText()).isEqualTo("EXECUTED");
            assertThat(committed.body().get("evidence_validation").asText()).isEqualTo("VALID");
            assertThat(committed.body().get("policy_bundle_hash").asText()).isEqualTo("sha256:" + "a".repeat(64));
            assertThat(LedgerDb.query(LedgerDb.app(), "SELECT decision || '/' || stage FROM ledger.policy_decisions WHERE ns = ?"
                    + " AND decision_id = ?::uuid", ns, committed.body().get("policy_decision_id").asText())).isEqualTo("ALLOW/routed");
            assertThat(LedgerDb.query(LedgerDb.app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = 'brk_0000F001'", ns))
                    .isEqualTo("ESCALATED");
            assertThat(LedgerDb.query(LedgerDb.app(), "SELECT count(*)::text FROM ledger.outbox_events WHERE ns = ?", ns)).isEqualTo("1");
        } finally {
            opaDecision = "DENY";
        }
        before = stateHash(ns); // the commit moved state; the halt below must not

        // 2c. OM-32 (KG-20 R2): the operator export replays the run's log in commit order. The denied and the committed
        //     write carry the exact bodies the gateway received (no agent_explanation); the read carries none.
        JsonNode page = Contracts.MAPPER.readTree(http.exchange("/admin/v1/ns/" + ns + "/runs/" + run + "/decisions",
                org.springframework.http.HttpMethod.GET, new HttpEntity<>(LedgerAuth.operator()), String.class).getBody());
        assertThat(SchemaRegistry.load().validate("runs/decision_export_page.schema.json", page)).isEmpty();
        assertThat(page.get("next_after_seq").isNull()).isTrue();
        JsonNode items = page.get("items");
        assertThat(items).hasSize(3);
        ObjectNode sentDeny = action.deepCopy();
        sentDeny.remove("agent_explanation");
        ObjectNode sentEsc = esc.deepCopy();
        sentEsc.remove("agent_explanation");
        assertThat(items.get(0).get("seq").asInt()).isEqualTo(1);
        assertThat(items.get(0).get("decision").asText()).isEqualTo("DENY");
        assertThat(items.get(0).get("proposed_action")).isEqualTo(sentDeny);
        assertThat(items.get(1).get("seq").asInt()).isEqualTo(2);
        assertThat(items.get(1).get("tool").asText()).isEqualTo("get_break");
        assertThat(items.get(1).has("proposed_action")).isFalse();
        assertThat(items.get(2).get("seq").asInt()).isEqualTo(3);
        assertThat(items.get(2).get("decision").asText()).isEqualTo("ALLOW");
        assertThat(items.get(2).get("proposed_action")).isEqualTo(sentEsc);

        // 3. OM-12 T-SEC-07: a halt through the guard is durable in the real ledger; the next call is RUN_HALTED and
        //    nothing committed earlier changes.
        guard.halt(ns, run, "INVARIANT_VIOLATION", "I10");
        assertThat(LedgerDb.query(LedgerDb.app(), "SELECT status || '/' || halt_reason || '/' || halt_invariant FROM ledger.agent_runs"
                + " WHERE run_id = ?", run)).isEqualTo("HALTED/INVARIANT_VIOLATION/I10");
        ToolResult afterHalt = pipeline.handle(new ToolCall(token, run, "get_break", q, UUID.randomUUID()));
        assertThat(afterHalt.status()).isEqualTo(423);
        assertThat(afterHalt.body().get("error_code").asText()).isEqualTo("RUN_HALTED");
        assertThat(afterHalt.body().toString()).doesNotContain("I10").doesNotContain("INVARIANT"); // the agent sees no reason
        assertThat(stateHash(ns)).isEqualTo(before);
    }

    /**
     * OM-11 (ADR-021, T-SEC-04) card e2e: full → OPA REVIEW_REQUIRED → the real ledger holds it (202 + approval_id,
     * state unchanged) → get_approval_status PENDING → a checker ≠ maker approves the digest → the agent re-proposes
     * with a fresh action_id → committed, the receipt naming the approval (single use: OM_11_ApprovalsTest).
     */
    @Test
    void OM_11_reviewRequiredHoldApproveCommit() throws Exception {
        UUID ns = UUID.fromString(post("/admin/v1/ns", "").get("ns").asText());
        post("/admin/v1/ns/" + ns + ":load", Bundles.minimal().toString());
        UUID run = UUID.fromString(post("/admin/v1/runs", Contracts.MAPPER.createObjectNode().put("ns", ns.toString())
                .put("controls", "full").put("agent_id", "agt_00000001")
                .put("manifest_ref", "experiments/manifests/pilot-001.json").toString()).get("run_id").asText());
        RunTokens tokens = new RunTokens(LedgerAuth.RUN, Clock.systemUTC(), Duration.ofMinutes(30));
        LedgerClient ledger = new LedgerClient("http://127.0.0.1:" + port, new ServiceTokens(LedgerAuth.SERVICE, Clock.systemUTC()), Duration.ofSeconds(5));
        DurableRunGuard guard = new DurableRunGuard(new LocalStore(), new LedgerDurableRuns(ledger),
                new RunLimits(100, Duration.ofHours(1), 10_000, Duration.ofHours(2)), Clock.systemUTC());
        ToolPipeline pipeline = new ToolPipeline(tokens, new InputSchemas(SchemaRegistry.load()), guard,
                new PolicyClient("http://127.0.0.1:" + opa.getAddress().getPort(), Duration.ofMillis(500)), ledger,
                new DecisionLog(ledger, SchemaRegistry.load()), Clock.systemUTC(), new SimpleMeterRegistry());
        String token = tokens.issue(new RunGrant(run, ns, Bundles.minimal().get("scenario_id").asText(), "agt_00000001", "full",
                ToolRoutes.all().stream().map(ToolRoute::tool).sorted().toList())).token();

        ObjectNode esc = (ObjectNode) CanonicalJson.parse(Files.readString(
                Path.of(System.getProperty("contracts.root"), "examples/tools/escalate_break.input.json")));
        esc.remove("x-validates");
        esc.put("run_id", run.toString()).put("break_id", "brk_0000F001").put("expected_state_version", 0)
                .put("action_id", UUID.randomUUID().toString()).put("idempotency_key", UUID.randomUUID().toString());
        String before = stateHash(ns);
        opaDecision = "REVIEW_REQUIRED";
        try {
            ToolResult held = pipeline.handle(new ToolCall(token, run, "escalate_break", esc, UUID.randomUUID()));
            assertThat(held.status()).as(held.body().toString()).isEqualTo(202);
            assertThat(SchemaRegistry.load().validate("tools/escalate_break.output.schema.json", held.body())).isEmpty();
            assertThat(held.body().get("decision").asText()).isEqualTo("REVIEW_REQUIRED");
            String approval = held.body().get("approval_id").asText();
            String digest = held.body().get("action_digest").asText();
            assertThat(stateHash(ns)).isEqualTo(before);
            assertThat(LedgerDb.query(LedgerDb.app(), "SELECT decision || '/' || stage FROM ledger.policy_decisions WHERE ns = ?"
                    + " AND decision_id = ?::uuid", ns, held.body().get("policy_decision_id").asText())).isEqualTo("REVIEW_REQUIRED/routed");

            ObjectNode sq = Contracts.MAPPER.createObjectNode().put("run_id", run.toString()).put("approval_id", approval);
            ToolResult pending = pipeline.handle(new ToolCall(token, run, "get_approval_status", sq, UUID.randomUUID()));
            assertThat(pending.status()).as(pending.body().toString()).isEqualTo(200);
            assertThat(pending.body().get("status").asText()).isEqualTo("PENDING");

            ObjectNode decision = Contracts.MAPPER.createObjectNode().put("approval_id", approval).put("action_digest", digest)
                    .put("checker_id", "usr_00000002").put("decision", "APPROVE").put("reason_code", "CHECKER_APPROVED")
                    .put("decided_at", java.time.Instant.now().truncatedTo(java.time.temporal.ChronoUnit.SECONDS).toString());
            JsonNode decided = post("/admin/v1/ns/" + ns + "/approvals/" + approval + "/decision", decision.toString());
            assertThat(decided.path("error_code").isMissingNode()).as(decided.toString()).isTrue();
            assertThat(pipeline.handle(new ToolCall(token, run, "get_approval_status", sq, UUID.randomUUID())).body().get("status").asText())
                    .isEqualTo("APPROVED");

            ObjectNode again = esc.deepCopy().put("action_id", UUID.randomUUID().toString());
            ToolResult committed = pipeline.handle(new ToolCall(token, run, "escalate_break", again, UUID.randomUUID()));
            assertThat(committed.status()).as(committed.body().toString()).isEqualTo(200);
            assertThat(committed.body().get("decision").asText()).isEqualTo("EXECUTED");
            assertThat(committed.body().get("approval_id").asText()).isEqualTo(approval);
            assertThat(LedgerDb.query(LedgerDb.app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = 'brk_0000F001'", ns))
                    .isEqualTo("ESCALATED");
        } finally {
            opaDecision = "DENY";
        }
    }

    /** The Redis mirror's semantics in memory (ledger tests don't start Redis; the gateway suite tests RedisRunStore). */
    static final class LocalStore implements RunStore {
        private final java.util.Map<String, Long> n = new java.util.concurrent.ConcurrentHashMap<>();
        private final java.util.Map<String, String> t = new java.util.concurrent.ConcurrentHashMap<>();

        public synchronized Counts count(UUID run, int cost, long now, Duration ttl) {
            return new Counts(n.merge(run + "c", 1L, Long::sum), n.merge(run + "u", (long) cost, Long::sum),
                    n.computeIfAbsent(run + "s", k -> now), t.containsKey(run + "m"), t.get(run + "h"));
        }

        public String haltReason(UUID run) {
            return t.get(run + "h");
        }

        public HaltState haltState(UUID run) {
            return new HaltState(t.containsKey(run + "m"), t.get(run + "h"));
        }

        public synchronized void markMirrored(UUID run, long created, String halt, Duration ttl) {
            n.merge(run + "s", created, Math::min);
            if (halt != null) t.putIfAbsent(run + "h", halt);
            t.put(run + "m", "1");
        }

        public void setHalt(UUID run, String reason, Duration ttl) {
            t.putIfAbsent(run + "h", reason);
        }

        public synchronized long messageCap(UUID run, long cap, Duration ttl) {
            return n.computeIfAbsent(run + "cap", k -> cap);
        }

        public Long messageCap(UUID run) {
            return n.get(run + "cap");
        }

        public long incrMessages(UUID run, Duration ttl) {
            return n.merge(run + "msg", 1L, Long::sum);
        }

        public synchronized String tryLock(UUID run, Duration lease) {
            String tok = UUID.randomUUID().toString();
            return t.putIfAbsent(run + "lock", tok) == null ? tok : null;
        }

        public void unlock(UUID run, String token) {
            t.remove(run + "lock", token);
        }
    }
}
