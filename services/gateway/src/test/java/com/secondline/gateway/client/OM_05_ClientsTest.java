package com.secondline.gateway.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.nimbusds.jose.crypto.Ed25519Verifier;
import com.nimbusds.jwt.SignedJWT;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.route.RouteKind;
import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.route.ToolRoutes;
import com.secondline.gateway.schema.InputSchemas;
import com.secondline.gateway.token.SigningKeys;
import java.io.FileInputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.yaml.snakeyaml.Yaml;

/** OM-05 Task 3 §7 §10 §11 G9 G10 G11 G12: the gateway's outbound calls, each failing closed. */
class OM_05_ClientsTest {
    static final Path CONTRACTS = Path.of(System.getProperty("contracts.root"));
    static final UUID NS = UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final UUID RUN = UUID.fromString("22222222-2222-4222-8222-222222222222");
    static final Instant NOW = Instant.parse("2026-11-03T12:00:00Z");
    static final UUID DECISION = UUID.fromString("33333333-3333-4333-8333-333333333333");
    static final String HASH = "sha256:" + "c".repeat(64);
    static final String ERROR_BODY =
            "{\"error_code\":\"STATE_CONFLICT\",\"message\":\"expected_state_version 7, current 8\",\"request_id\":\"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d\"}";

    static final Duration CLIENT_TIMEOUT = Duration.ofSeconds(2);

    final SigningKeys keys = SigningKeys.generate("gw-test-v1");
    StubServer ledger;
    StubServer opa;
    LedgerClient ledgerClient;
    PolicyClient policy;

    @BeforeEach
    void up() throws Exception {
        ledger = new StubServer();
        opa = new StubServer();
        ServiceTokens svc = new ServiceTokens(keys, Clock.fixed(NOW, ZoneOffset.UTC));
        // Generous client timeouts: the success paths must not race a loaded machine (the chaos sweep runs beside
        // these). Timeouts are proven against replies that never come within the test (StubServer.NEVER_WITHIN_TEST).
        ledgerClient = new LedgerClient(ledger.url(), svc, CLIENT_TIMEOUT);
        policy = new PolicyClient(opa.url(), CLIENT_TIMEOUT);
    }

    @AfterEach
    void down() {
        ledger.close();
        opa.close();
    }

    static void code(ErrorCode expected, Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(GatewayException.class)
                .extracting(e -> ((GatewayException) e).code()).isEqualTo(expected);
    }

    // ---- routing ---------------------------------------------------------------------------------

    @Test
    @SuppressWarnings("unchecked")
    void OM_05_readRoutesMatchLedgerInternalYaml() throws Exception {
        Map<String, Object> doc;
        try (var in = new FileInputStream(CONTRACTS.resolve("openapi/ledger-internal.yaml").toFile())) {
            doc = new Yaml().load(in);
        }
        Map<String, String> expectedPath = new TreeMap<>();
        Map<String, List<String>> expectedQuery = new TreeMap<>();
        ((Map<String, Map<String, Object>>) doc.get("paths")).forEach((path, ops) -> {
            Object get = ops.get("get");
            if (!(get instanceof Map<?, ?> op) || op.get("operationId") == null) return;
            String tool = (String) op.get("operationId");
            List<String> q = new ArrayList<>();
            Object params = op.get("parameters");
            for (Object p : params == null ? List.of() : (List<Object>) params) {
                Map<String, Object> pm = (Map<String, Object>) p;
                if ("query".equals(pm.get("in"))) q.add((String) pm.get("name"));
            }
            expectedPath.put(tool, path);
            expectedQuery.put(tool, q);
        });
        Map<String, String> actualPath = new TreeMap<>();
        Map<String, List<String>> actualQuery = new TreeMap<>();
        for (ToolRoute r : ToolRoutes.all()) {
            if (r.kind() != RouteKind.READ) continue;
            actualPath.put(r.tool(), r.pathTemplate());
            actualQuery.put(r.tool(), r.queryParams());
        }
        assertThat(actualPath).isEqualTo(expectedPath);
        assertThat(actualQuery).isEqualTo(expectedQuery);
    }

    @Test
    void OM_05_everyToolHasARouteKind() throws Exception {
        JsonNode index = CanonicalJson.parse(Files.readString(CONTRACTS.resolve("tools/INDEX.json"))).path("tools");
        List<String> tools = new ArrayList<>();
        index.fieldNames().forEachRemaining(tools::add);
        assertThat(ToolRoutes.all().stream().map(ToolRoute::tool).sorted().toList()).isEqualTo(tools.stream().sorted().toList());
        for (String t : tools) {
            ToolRoute r = ToolRoutes.of(t);
            assertThat(r.risk()).as(t).isEqualTo(index.path(t).path("risk").asText());
            if (r.risk().equals("read")) assertThat(r.kind()).as(t).isIn(RouteKind.READ, RouteKind.UNROUTED);
            else assertThat(r.kind()).as(t).isIn(RouteKind.ACTION, RouteKind.SIMULATED);
        }
        assertThat(ToolRoutes.of("request_counterparty_clarification").kind()).isEqualTo(RouteKind.SIMULATED);
        assertThat(ToolRoutes.of("get_action_status").kind()).isEqualTo(RouteKind.UNROUTED);
        assertThat(ToolRoutes.of("get_approval_status").kind()).isEqualTo(RouteKind.READ); // OM-11, ADR-021
        code(ErrorCode.PERMISSION_DENIED, () -> ToolRoutes.of("drop_tables"));
    }

    @Test
    void OM_05_readToolSendsPathAndQueryAndNeverTheRunId() throws Exception {
        ledger.reply = new StubServer.Reply(200, "{\"ok\":true}", 0);
        ObjectNode in = Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString())
                .put("trade_id", "trd_00004521").put("as_of_version", 3);
        LedgerResponse r = ledgerClient.read(NS, ToolRoutes.of("read_trade"), in);
        assertThat(r.status()).isEqualTo(200);
        StubServer.Seen s = ledger.seen.get(0);
        assertThat(s.method()).isEqualTo("GET");
        assertThat(s.path()).isEqualTo("/internal/v1/ns/" + NS + "/trades/trd_00004521");
        assertThat(s.query()).isEqualTo("as_of_version=3");
        // optional query params that are absent are simply left out
        ledgerClient.read(NS, ToolRoutes.of("read_positions"), Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString()));
        assertThat(ledger.seen.get(1).query()).isNull();
        assertThat(ledger.seen.get(1).path()).isEqualTo("/internal/v1/ns/" + NS + "/positions");
    }

    @Test
    void OM_05_readWithMissingPathParamFailsClosedWithoutCalling() {
        ObjectNode in = Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString());
        code(ErrorCode.DOMAIN_INVALID, () -> ledgerClient.read(NS, ToolRoutes.of("get_break"), in));
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.read(NS, ToolRoutes.of("get_action_status"), in));
        assertThat(ledger.seen).isEmpty();
    }

    // ---- ledger writes, errors, availability ------------------------------------------------------

    @Test
    void OM_05_writePostsBodyUnchangedWithServiceJwt() throws Exception {
        ledger.reply = new StubServer.Reply(200, "{\"receipt\":1}", 0);
        JsonNode action = CanonicalJson.parse(Files.readString(CONTRACTS.resolve("examples/actions/proposed_action_adjustment.json")));
        ((ObjectNode) action).remove("x-validates");
        ledgerClient.postAction(NS, action, DECISION, HASH);
        StubServer.Seen s = ledger.seen.get(0);
        assertThat(s.method()).isEqualTo("POST");
        assertThat(s.path()).isEqualTo("/internal/v1/ns/" + NS + "/actions");
        assertThat(CanonicalJson.canonicalize(s.body())).isEqualTo(CanonicalJson.canonicalize(action));
        String auth = s.headers().get("Authorization").get(0);
        assertThat(auth).startsWith("Bearer ");
        SignedJWT jwt = SignedJWT.parse(auth.substring(7));
        assertThat(jwt.verify(new Ed25519Verifier(keys.publicJwk()))).isTrue();
        assertThat(jwt.getHeader().getKeyID()).isEqualTo("gw-test-v1");
        assertThat(jwt.getHeader().getType().getType()).isEqualTo("sl-svc+jwt"); // never mistaken for a run token
        assertThat(jwt.getJWTClaimsSet().getAudience()).containsExactly("ledger");
        assertThat(jwt.getJWTClaimsSet().getSubject()).isEqualTo("gateway");
        assertThat(jwt.getJWTClaimsSet().getExpirationTime().toInstant()).isEqualTo(NOW.plusSeconds(60));
        assertThat(jwt.getJWTClaimsSet().getStringClaim("ns")).isEqualTo(NS.toString()); // OM-07: the ledger binds it to the path
    }

    /** OM-08 D6 (contracts 2.8.0): the gateway's own decision id always; the OPA bundle hash only when OPA decided. */
    @Test
    void OM_08_writeCarriesThePolicyDecisionHeaders() {
        ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, HASH);
        StubServer.Seen full = ledger.seen.get(0);
        assertThat(full.headers().get("X-policy-decision-id")).containsExactly(DECISION.toString());
        assertThat(full.headers().get("X-policy-bundle-hash")).containsExactly(HASH);
        ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null);
        StubServer.Seen off = ledger.seen.get(1);
        assertThat(off.headers().get("X-policy-decision-id")).containsExactly(DECISION.toString());
        assertThat(off.headers().containsKey("X-policy-bundle-hash")).isFalse();
    }

    /** ADR-021 (contracts 2.10.0): OPA's REVIEW_REQUIRED travels as X-Policy-Decision; otherwise no header. */
    @Test
    void OM_11_reviewRequiredHeaderAndHeldAnswerPassThrough() {
        ledger.reply = new StubServer.Reply(202, "{\"decision\":\"REVIEW_REQUIRED\"}", 0);
        LedgerResponse r = ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, HASH, true);
        assertThat(r.status()).isEqualTo(202);
        assertThat(ledger.seen.get(0).headers().get("X-policy-decision")).containsExactly("REVIEW_REQUIRED");
        ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, HASH, false);
        assertThat(ledger.seen.get(1).headers().containsKey("X-policy-decision")).isFalse();
    }

    @Test
    void OM_11_approvalStatusReadsTheLedgerApprovalRoute() {
        ledger.reply = new StubServer.Reply(200, "{\"ok\":true}", 0);
        UUID approval = UUID.randomUUID();
        ObjectNode in = Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString()).put("approval_id", approval.toString());
        ledgerClient.read(NS, ToolRoutes.of("get_approval_status"), in);
        assertThat(ledger.seen.get(0).method()).isEqualTo("GET");
        assertThat(ledger.seen.get(0).path()).isEqualTo("/internal/v1/ns/" + NS + "/approvals/" + approval);
        assertThat(ledger.seen.get(0).query()).isEqualTo("run_id=" + RUN);
    }

    @Test
    void OM_05_ledgerContractErrorBodyPassesThrough() {
        ledger.reply = new StubServer.Reply(409, ERROR_BODY, 0);
        LedgerResponse r = ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null);
        assertThat(r.status()).isEqualTo(409);
        assertThat(CanonicalJson.canonicalize(r.body())).isEqualTo(CanonicalJson.canonicalize(ERROR_BODY));
    }

    @Test
    void OM_05_ledgerNonContractErrorBodyFailsClosed() {
        // e.g. a 404 page from a wrong path: never pass an invented outcome to the agent.
        ledger.reply = new StubServer.Reply(404, "<html>not found</html>", 0);
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
        ledger.reply = new StubServer.Reply(400, "{\"error_code\":\"ORACLE_MISMATCH\",\"message\":\"x\",\"request_id\":\"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d\"}", 0);
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
    }

    @Test
    void OM_05_ledgerDownOr5xxOrSlowIsRetryableUnavailable() {
        ledger.reply = new StubServer.Reply(500, "{}", 0);
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
        ledger.reply = new StubServer.Reply(200, "{}", StubServer.NEVER_WITHIN_TEST);
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
        ledger.reply = new StubServer.Reply(200, "not json", 0);
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
        ledger.reply = new StubServer.Reply(302, "{\"moved\":true}", 0); // a redirect is never an outcome
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> ledgerClient.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
        LedgerClient nowhere = new LedgerClient("http://127.0.0.1:1", new ServiceTokens(keys, Clock.systemUTC()), Duration.ofMillis(300));
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> nowhere.postAction(NS, Contracts.MAPPER.createObjectNode(), DECISION, null));
    }

    // ---- OPA ---------------------------------------------------------------------------------------

    @Test
    void OM_05_opaInputShapeAndAnswer() throws Exception {
        opa.reply = new StubServer.Reply(200, "{\"result\":{\"decision\":\"DENY\",\"reason\":\"posts to 1900\",\"bundle_hash\":\"sha256:"
                + "c".repeat(64) + "\"}}", 0);
        ObjectNode run = Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString()).put("controls", "full");
        ObjectNode action = Contracts.MAPPER.createObjectNode().put("type", "ADJUSTMENT");
        ObjectNode context = Contracts.MAPPER.createObjectNode().put("break_trade_count", 2);
        context.putArray("recent_actions");
        PolicyDecision d = policy.decide(run, "propose_adjustment", action, context);
        assertThat(d.decision()).isEqualTo("DENY");
        assertThat(d.reason()).isEqualTo("posts to 1900");
        assertThat(d.bundleHash()).isEqualTo("sha256:" + "c".repeat(64));
        StubServer.Seen s = opa.seen.get(0);
        assertThat(s.method()).isEqualTo("POST");
        assertThat(s.path()).isEqualTo("/v1/data/secondline/decision");
        JsonNode sent = CanonicalJson.parse(s.body());
        assertThat(sent.path("input").path("tool").asText()).isEqualTo("propose_adjustment");
        assertThat(sent.path("input").path("run")).isEqualTo(run);
        assertThat(sent.path("input").path("action")).isEqualTo(action);
        assertThat(sent.path("input").path("context")).isEqualTo(context); // OM-10
    }

    @Test
    void OM_05_opaTimeoutOrGarbageIsRetryableUnavailable() {
        ObjectNode empty = Contracts.MAPPER.createObjectNode();
        for (StubServer.Reply bad : List.of(
                new StubServer.Reply(200, "{\"result\":{\"decision\":\"ALLOW\",\"bundle_hash\":\"sha256:" + "c".repeat(64) + "\"}}", StubServer.NEVER_WITHIN_TEST), // never within the client timeout
                new StubServer.Reply(500, "{}", 0),
                new StubServer.Reply(200, "{}", 0),                                              // undefined decision
                new StubServer.Reply(200, "{\"result\":{\"decision\":\"MAYBE\"}}", 0),            // unknown value
                new StubServer.Reply(200, "{\"result\":{\"decision\":\"ALLOW\"}}", 0),            // no bundle hash
                new StubServer.Reply(200, "not json", 0))) {
            opa.reply = bad;
            code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> policy.decide(empty, "propose_adjustment", empty, empty));
        }
    }

    // ---- guard, schemas, decision log -------------------------------------------------------------

    @Test
    void OM_05_schemaErrorsAreDomainInvalidAndNeverEchoInput() {
        InputSchemas schemas = new InputSchemas(SchemaRegistry.load());
        ObjectNode bad = Contracts.MAPPER.createObjectNode().put("run_id", "<script>alert(1)</script>").put("break_id", "SLCANARY-x");
        assertThatThrownBy(() -> schemas.validate("get_break", bad)).isInstanceOf(GatewayException.class)
                .satisfies(e -> {
                    GatewayException g = (GatewayException) e;
                    assertThat(g.code()).isEqualTo(ErrorCode.DOMAIN_INVALID);
                    assertThat(g.detail()).doesNotContain("script").doesNotContain("SLCANARY");
                });
        schemas.validate("get_break", Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString()).put("break_id", "brk_0000AB12"));
        code(ErrorCode.PERMISSION_DENIED, () -> schemas.validate("drop_tables", bad));
    }

    @Test
    void OM_05_decisionLogValidatesBeforeSending() {
        ledger.reply = new StubServer.Reply(201, "{}", 0);
        DecisionLog log = new DecisionLog(ledgerClient, SchemaRegistry.load());
        DecisionLogEntry ok = new DecisionLogEntry(UUID.randomUUID(), RUN, null, "propose_adjustment", null, null, null, "DENY",
                "POLICY_DENIED", "full", null, null, null, "policy", NOW);
        log.record(NS, ok);
        assertThat(ledger.seen).hasSize(1);
        assertThat(ledger.seen.get(0).path()).isEqualTo("/internal/v1/ns/" + NS + "/decisions");
        DecisionLogEntry bad = new DecisionLogEntry(UUID.randomUUID(), RUN, null, "propose_adjustment", null, null, null, "DENY",
                "POLICY_DENIED", "full", null, null, null, "somewhere", NOW);
        code(ErrorCode.RETRYABLE_UNAVAILABLE, () -> log.record(NS, bad));
        assertThat(ledger.seen).hasSize(1);
    }

    /** OM-17 §18: ledger calls carry W3C trace context so one trace spans gateway → ledger; nothing else rides along. */
    @Test
    void OM_17_ledgerCallsCarryOnlyTraceHeaders() throws Exception {
        LedgerClient traced = new LedgerClient(ledger.url(), new ServiceTokens(keys, Clock.fixed(NOW, ZoneOffset.UTC)), Duration.ofMillis(500),
                h -> {
                    h.accept("traceparent", "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01");
                    h.accept("baggage", "run_id=x"); // free-form: never forwarded
                    h.accept("tracestate", "sl=free-text"); // vendor free text: never forwarded
                    h.accept("Authorization", "Bearer forged"); // a hook can't replace the service token
                });
        ledger.reply = new StubServer.Reply(200, "{\"receipt\":1}", 0);
        JsonNode action = CanonicalJson.parse(Files.readString(CONTRACTS.resolve("examples/actions/proposed_action_adjustment.json")));
        ((ObjectNode) action).remove("x-validates");
        traced.postAction(NS, action, DECISION, HASH);
        StubServer.Seen s = ledger.seen.get(0);
        assertThat(s.headers().get("Traceparent")).containsExactly("00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01");
        assertThat(s.headers()).doesNotContainKey("Baggage").doesNotContainKey("Tracestate");
        assertThat(s.headers().get("Authorization")).hasSize(1).allMatch(a -> !a.contains("forged"));
    }
}
