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
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.opentelemetry.sdk.testing.exporter.InMemorySpanExporter;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/**
 * OM-17 §18 REQ-014 MET-10: one trace spans gateway → ledger (W3C traceparent from the gateway's LedgerClient), the
 * ledger's action span carries run_id / action_id / tx_id / decision and nothing off its allowlist, and the review
 * gauges (approvals pending, halted runs) follow the database.
 */
@org.springframework.boot.test.autoconfigure.actuate.observability.AutoConfigureObservability(metrics = false)
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = "management.tracing.sampling.probability=1.0")
class OM_17_TraceAcrossServicesTest {
    static final InMemorySpanExporter SPANS = InMemorySpanExporter.create();
    static final String TRACE = "0af7651916cd43dd8448eb211c80319c";
    static HttpServer opa;
    static volatile String opaDecision = "REVIEW_REQUIRED";

    @TestConfiguration
    static class Exporter {
        @Bean
        InMemorySpanExporter om17LedgerSpans() {
            return SPANS;
        }
    }

    @DynamicPropertySource
    static void db(DynamicPropertyRegistry r) {
        LedgerDb.migrate();
        r.add("spring.datasource.url", LedgerDb::jdbcUrl);
        r.add("spring.datasource.username", () -> "ledger_svc");
        r.add("spring.datasource.password", () -> LedgerDb.APP_PW);
        LedgerAuth.register(r);
    }

    @BeforeAll
    static void opaStub() throws Exception {
        opa = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        opa.createContext("/v1/data/secondline/decision", ex -> {
            byte[] out = ("{\"result\":{\"decision\":\"" + opaDecision + "\",\"reason\":\"needs a checker\",\"bundle_hash\":\"sha256:"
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

    @LocalServerPort int port;
    @Autowired TestRestTemplate http;
    @Autowired MeterRegistry meters;
    @Autowired List<SpanExporter> exporters;

    JsonNode post(String path, String json) throws Exception {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.setBearerAuth(LedgerAuth.OPERATOR);
        return Contracts.MAPPER.readTree(http.postForEntity(path, new HttpEntity<>(json, h), String.class).getBody());
    }

    record Wired(UUID ns, UUID run, ToolPipeline pipeline, String token) {}

    Wired wire(String controls) throws Exception {
        UUID ns = UUID.fromString(post("/admin/v1/ns", "").get("ns").asText());
        post("/admin/v1/ns/" + ns + ":load", Bundles.minimal().toString());
        UUID run = UUID.fromString(post("/admin/v1/runs", Contracts.MAPPER.createObjectNode().put("ns", ns.toString())
                .put("controls", controls).put("agent_id", "agt_00000001")
                .put("manifest_ref", "experiments/manifests/pilot-001.json").toString()).get("run_id").asText());
        RunTokens tokens = new RunTokens(LedgerAuth.RUN, Clock.systemUTC(), Duration.ofMinutes(30));
        // the gateway's side of the hop: its LedgerClient injects the caller's W3C context (here a fixed parent)
        LedgerClient ledger = new LedgerClient("http://127.0.0.1:" + port, new ServiceTokens(LedgerAuth.SERVICE, Clock.systemUTC()),
                Duration.ofSeconds(5), h -> h.accept("traceparent", "00-" + TRACE + "-b7ad6b7169203331-01"));
        DurableRunGuard guard = new DurableRunGuard(new OM_05_GatewayAgainstLedgerTest.LocalStore(), new LedgerDurableRuns(ledger),
                new RunLimits(100, Duration.ofHours(1), 10_000, Duration.ofHours(2)), Clock.systemUTC());
        ToolPipeline pipeline = new ToolPipeline(tokens, new InputSchemas(SchemaRegistry.load()), guard,
                new PolicyClient("http://127.0.0.1:" + opa.getAddress().getPort(), Duration.ofMillis(500)), ledger,
                new DecisionLog(ledger, SchemaRegistry.load()), Clock.systemUTC(), new SimpleMeterRegistry());
        String token = tokens.issue(new RunGrant(run, ns, Bundles.minimal().get("scenario_id").asText(), "agt_00000001", controls,
                ToolRoutes.all().stream().map(ToolRoute::tool).sorted().toList())).token();
        return new Wired(ns, run, pipeline, token);
    }

    static ObjectNode escalate(UUID run) throws Exception {
        ObjectNode esc = (ObjectNode) CanonicalJson.parse(Files.readString(
                Path.of(System.getProperty("contracts.root"), "examples/tools/escalate_break.input.json")));
        esc.remove("x-validates");
        return esc.put("run_id", run.toString()).put("break_id", "brk_0000F001").put("expected_state_version", 0)
                .put("action_id", UUID.randomUUID().toString()).put("idempotency_key", UUID.randomUUID().toString());
    }

    static java.util.Set<String> keys(SpanData s) {
        return s.getAttributes().asMap().keySet().stream().map(io.opentelemetry.api.common.AttributeKey::getKey)
                .collect(java.util.stream.Collectors.toSet());
    }

    @Test
    void OM_17_everyLedgerSpanExporterIsWrapped() {
        assertThat(exporters).isNotEmpty().allMatch(e -> e instanceof com.secondline.ledger.observe.FilteringSpanExporter);
    }

    @Test
    void OM_17_oneTraceFromGatewayToLedgerWithActionTags() throws Exception {
        Wired w = wire("off");
        SPANS.reset();
        ObjectNode esc = escalate(w.run());
        ToolResult r = w.pipeline().handle(new ToolCall(w.token(), w.run(), "escalate_break", esc, UUID.randomUUID()));
        assertThat(r.status()).as(r.body().toString()).isEqualTo(200);
        String action = esc.get("action_id").asText();
        long deadline = System.nanoTime() + 12_000_000_000L; // BatchSpanProcessor flushes every 5 s
        SpanData span = null;
        while (span == null && System.nanoTime() < deadline) {
            span = SPANS.getFinishedSpanItems().stream().filter(s -> action.equals(s.getAttributes().get(
                    io.opentelemetry.api.common.AttributeKey.stringKey("action_id")))).findFirst().orElse(null);
            if (span == null) Thread.sleep(50);
        }
        assertThat(span).as("ledger action span").isNotNull();
        assertThat(span.getTraceId()).isEqualTo(TRACE);
        assertThat(span.getAttributes().get(io.opentelemetry.api.common.AttributeKey.stringKey("run_id"))).isEqualTo(w.run().toString());
        assertThat(span.getAttributes().get(io.opentelemetry.api.common.AttributeKey.stringKey("decision"))).isEqualTo("EXECUTED");
        assertThat(keys(span)).contains("run_id", "action_id", "decision").isSubsetOf(com.secondline.ledger.observe.FilteringSpanExporter.ALLOWED);
        // tx_id = the receipt's ledger_transaction_id when the action posted one (ESCALATE is status-only: none)
        JsonNode tx = r.body().get("ledger_transaction_id");
        assertThat(span.getAttributes().get(io.opentelemetry.api.common.AttributeKey.stringKey("tx_id")))
                .isEqualTo(tx == null || tx.isNull() ? null : tx.asText());
        assertThat(span.getName()).matches(com.secondline.ledger.observe.FilteringSpanExporter.SPAN_NAME);
        assertThat(span.getResource().getAttributes().size()).isEqualTo(1);
        // the gateway's ledger calls for this tool call (run-state read, action, decision log) all join the caller's trace
        assertThat(SPANS.getFinishedSpanItems().stream().filter(s -> s.getTraceId().equals(TRACE)).map(SpanData::getName))
                .anyMatch(n -> n.startsWith("http post /internal/v1/ns/{ns}/actions"));
    }

    @Test
    void OM_17_approvalsPendingAndHaltedRunsGaugesFollowTheDb() throws Exception {
        Wired w = wire("full");
        double pending = meters.get("ledger.approvals.pending").gauge().value();
        double halted = meters.get("ledger.runs.halted").gauge().value();
        opaDecision = "REVIEW_REQUIRED";
        ToolResult held = w.pipeline().handle(new ToolCall(w.token(), w.run(), "escalate_break", escalate(w.run()), UUID.randomUUID()));
        assertThat(held.status()).as(held.body().toString()).isEqualTo(202);
        assertThat(meters.get("ledger.approvals.pending").gauge().value()).isEqualTo(pending + 1);
        LedgerDb.exec(LedgerDb.superuser(), "UPDATE ledger.agent_runs SET status = 'HALTED', halt_reason = 'BUDGET_EXCEEDED',"
                + " halted_at = now() WHERE run_id = ?", w.run());
        assertThat(meters.get("ledger.runs.halted").gauge().value()).isEqualTo(halted + 1);
    }
}
