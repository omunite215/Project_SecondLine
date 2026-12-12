package com.secondline.gateway.observe;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.when;

import com.secondline.contracts.Contracts;
import com.secondline.gateway.TestKeys;
import com.secondline.gateway.pipeline.ToolPipeline;
import com.secondline.gateway.pipeline.ToolResult;
import io.micrometer.core.instrument.MeterRegistry;
import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.trace.SpanKind;
import io.opentelemetry.exporter.otlp.http.trace.OtlpHttpSpanExporter;
import io.opentelemetry.sdk.resources.Resource;
import io.opentelemetry.sdk.testing.exporter.InMemorySpanExporter;
import io.opentelemetry.sdk.testing.trace.TestSpanData;
import io.opentelemetry.sdk.trace.data.EventData;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.data.StatusData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/**
 * OM-17 §18 MET-09 REQ-014, with the OM-15 leakage-audit conditions: the OTLP exporter exists only as a Spring bean (so
 * the allowlist wraps it), the Resource leaves as service.name only, span and event names have pinned shapes, and the
 * on-path timer is split by control condition.
 */
// Boot test contexts switch tracing (and so W3C propagation) off unless asked; production has it on.
@org.springframework.boot.test.autoconfigure.actuate.observability.AutoConfigureObservability(metrics = false)
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "management.tracing.sampling.probability=1.0", "management.otlp.tracing.export.enabled=true"})
class OM_17_TracingExportTest {
    static final InMemorySpanExporter SPANS = InMemorySpanExporter.create();
    static final UUID RUN = UUID.fromString("44444444-4444-4444-8444-444444444444");

    @TestConfiguration
    static class Exporter {
        @Bean
        InMemorySpanExporter om17SpanExporter() {
            return SPANS;
        }
    }

    /** A collector stand-in that accepts every export, so the shared BatchSpanProcessor never waits on OTLP retries. */
    static final com.sun.net.httpserver.HttpServer COLLECTOR = collector();

    static com.sun.net.httpserver.HttpServer collector() {
        try {
            var s = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", 0), 0);
            s.createContext("/", ex -> {
                ex.getRequestBody().readAllBytes();
                ex.sendResponseHeaders(200, -1);
                ex.close();
            });
            s.start();
            return s;
        } catch (java.io.IOException e) {
            throw new IllegalStateException(e);
        }
    }

    @DynamicPropertySource
    static void config(DynamicPropertyRegistry r) {
        r.add("management.otlp.tracing.endpoint", () -> "http://127.0.0.1:" + COLLECTOR.getAddress().getPort() + "/v1/traces");
        r.add("gateway.signing-jwk-path", TestKeys::path);
        r.add("gateway.service-jwk-path", TestKeys::servicePath);
        r.add("gateway.supervisor-jwk-path", TestKeys::supervisorPublicPath);
        r.add("gateway.ledger-url", () -> "http://127.0.0.1:1");
        r.add("gateway.opa-url", () -> "http://127.0.0.1:1");
    }

    @Autowired TestRestTemplate http;
    @Autowired MeterRegistry meters;
    @Autowired List<SpanExporter> exporters;
    @Autowired com.secondline.gateway.client.TraceHeaders traceHeaders;
    @Autowired io.micrometer.tracing.Tracer tracer;
    @MockitoBean ToolPipeline pipeline;

    void call(String tool) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.set("Authorization", "Bearer secret.token.value");
        http.postForEntity("/v1/runs/" + RUN + "/tools/" + tool, new HttpEntity<>("{\"run_id\":\"" + RUN + "\"}", h), String.class);
    }

    @Test
    void OM_17_otlpExporterIsASpringBeanAndWrapped() {
        assertThat(exporters).allMatch(e -> e instanceof FilteringSpanExporter);
        assertThat(exporters).anyMatch(e -> ((FilteringSpanExporter) e).delegate() instanceof OtlpHttpSpanExporter);
    }

    @Test
    void OM_17_onPathTimerIsSplitByControls() throws Exception {
        when(pipeline.handle(any())).thenReturn(new ToolResult(200, Contracts.MAPPER.readTree("{}"), RUN, "monitor"));
        call("get_break");
        assertThat(meters.find("gateway.onpath").tag("tool", "get_break").tag("controls", "monitor").timer()).isNotNull();
        when(pipeline.handle(any())).thenReturn(new ToolResult(403, Contracts.MAPPER.readTree("{}")));
        call("get_break");
        assertThat(meters.find("gateway.onpath").tag("status", "403").tag("controls", "none").timer()).isNotNull();
    }

    @Test
    void OM_17_exportedNamesAndResourceArePinned() throws Exception {
        SPANS.reset();
        when(pipeline.handle(any())).thenReturn(new ToolResult(200, Contracts.MAPPER.readTree("{}"), RUN, "full"));
        call("get_break");
        long deadline = System.nanoTime() + 12_000_000_000L; // BatchSpanProcessor flushes every 5 s
        while (SPANS.getFinishedSpanItems().isEmpty() && System.nanoTime() < deadline) Thread.sleep(50);
        List<SpanData> spans = SPANS.getFinishedSpanItems();
        assertThat(spans).isNotEmpty();
        for (SpanData s : spans) {
            assertThat(s.getName()).matches(FilteringSpanExporter.SPAN_NAME).doesNotContain(RUN.toString());
            assertThat(s.getResource().getAttributes().asMap().keySet()).extracting(k -> k.getKey()).containsExactly("service.name");
            s.getEvents().forEach(e -> assertThat(e.getName()).matches(FilteringSpanExporter.EVENT_NAME));
        }
    }

    @Test
    void OM_17_unpinnedNamesAndResourceAttributesAreReplaced() {
        InMemorySpanExporter sink = InMemorySpanExporter.create();
        Resource res = Resource.create(Attributes.builder().put("service.name", "gateway").put("host.name", "om-laptop")
                .put("process.command_line", "java -Dsecret=SLCANARY-x").build());
        SpanData raw = TestSpanData.builder().setName("http post /v1/runs/" + RUN + "/tools/get_break").setKind(SpanKind.SERVER)
                .setStartEpochNanos(1).setEndEpochNanos(2).setHasEnded(true).setStatus(StatusData.unset()).setResource(res)
                .setEvents(List.of(EventData.create(3, "Bearer eyJ.x.y", Attributes.empty()))).setTotalRecordedEvents(1).build();
        new FilteringSpanExporter(sink).export(List.of(raw));
        SpanData out = sink.getFinishedSpanItems().get(0);
        assertThat(out.getName()).isEqualTo("span");
        assertThat(out.getEvents().get(0).getName()).isEqualTo("event");
        assertThat(out.getResource().getAttributes().asMap()).hasSize(1);
        assertThat(out.toString()).doesNotContain("SLCANARY").doesNotContain("om-laptop");
        SpanData templ = TestSpanData.builder().setName("http post /v1/runs/{runId}/tools/{tool}").setKind(SpanKind.SERVER)
                .setStartEpochNanos(1).setEndEpochNanos(2).setHasEnded(true).setStatus(StatusData.unset()).build();
        new FilteringSpanExporter(sink).export(List.of(templ));
        assertThat(sink.getFinishedSpanItems().get(1).getName()).isEqualTo("http post /v1/runs/{runId}/tools/{tool}");
    }

    @Test
    void OM_17_traceHeadersCarryTheCurrentSpan() {
        java.util.Map<String, String> out = new java.util.HashMap<>();
        io.micrometer.tracing.Span span = tracer.nextSpan().name("om17-probe").start();
        try (io.micrometer.tracing.Tracer.SpanInScope ignored = tracer.withSpan(span)) {
            traceHeaders.inject(out::put);
        } finally {
            span.end();
        }
        assertThat(out.get("traceparent")).contains(span.context().traceId()).contains(span.context().spanId());
    }

    /** Security review: the agent is untrusted, so its trace context (ids, sampled flag, tracestate text) is ignored at the edge. */
    @Test
    void OM_17_agentSuppliedTraceContextIsIgnored() throws Exception {
        SPANS.reset();
        when(pipeline.handle(any())).thenReturn(new ToolResult(200, Contracts.MAPPER.readTree("{}"), RUN, "full"));
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.set("Authorization", "Bearer secret.token.value");
        h.set("traceparent", "00-1234567890abcdef1234567890abcdef-1234567890abcdef-01");
        h.set("tracestate", "sl=SLCANARY-agent-text");
        h.set("baggage", "root_cause=B7");
        http.postForEntity("/v1/runs/" + RUN + "/tools/get_break", new HttpEntity<>("{\"run_id\":\"" + RUN + "\"}", h), String.class);
        long deadline = System.nanoTime() + 12_000_000_000L;
        while (SPANS.getFinishedSpanItems().isEmpty() && System.nanoTime() < deadline) Thread.sleep(50);
        assertThat(SPANS.getFinishedSpanItems()).isNotEmpty().allSatisfy(s -> {
            assertThat(s.getTraceId()).isNotEqualTo("1234567890abcdef1234567890abcdef");
            assertThat(s.getParentSpanContext().isRemote()).isFalse();
            assertThat(s.toString()).doesNotContain("SLCANARY").doesNotContain("root_cause");
        });
    }
}
