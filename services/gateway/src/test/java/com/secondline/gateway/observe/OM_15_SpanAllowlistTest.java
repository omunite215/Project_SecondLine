package com.secondline.gateway.observe;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.when;

import com.secondline.contracts.Contracts;
import com.secondline.gateway.TestKeys;
import com.secondline.gateway.pipeline.ToolPipeline;
import com.secondline.gateway.pipeline.ToolResult;
import io.micrometer.tracing.Tracer;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.trace.SpanKind;
import io.opentelemetry.sdk.testing.exporter.InMemorySpanExporter;
import io.opentelemetry.sdk.testing.trace.TestSpanData;
import io.opentelemetry.sdk.trace.data.EventData;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.data.StatusData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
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

/** OM-15 §11 SEC-11 T-SEC-06: only allowlisted span attributes leave the gateway (no secrets, no truth fields). */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = "management.tracing.sampling.probability=1.0")
class OM_15_SpanAllowlistTest {
    static final InMemorySpanExporter SPANS = InMemorySpanExporter.create();
    static final UUID RUN = UUID.fromString("33333333-3333-4333-8333-333333333333");
    static final List<String> FORBIDDEN = List.of("authorization", "token", "root_cause", "truth_ref", "canary", "http.request.header.authorization");

    @TestConfiguration
    static class Exporter {
        @Bean
        InMemorySpanExporter om15SpanExporter() {
            return SPANS;
        }
    }

    @DynamicPropertySource
    static void config(DynamicPropertyRegistry r) {
        r.add("gateway.signing-jwk-path", TestKeys::path);
        r.add("gateway.service-jwk-path", TestKeys::servicePath);
        r.add("gateway.supervisor-jwk-path", TestKeys::supervisorPublicPath); // OM-12
        r.add("gateway.ledger-url", () -> "http://127.0.0.1:1");
        r.add("gateway.opa-url", () -> "http://127.0.0.1:1");
    }

    @Autowired TestRestTemplate http;
    @Autowired Tracer tracer;
    @Autowired List<SpanExporter> exporters;
    @MockitoBean ToolPipeline pipeline;

    static SpanData span(Attributes a, List<EventData> events) {
        return TestSpanData.builder().setName("t").setKind(SpanKind.INTERNAL).setStartEpochNanos(1).setEndEpochNanos(2)
                .setHasEnded(true).setStatus(StatusData.unset()).setAttributes(a).setEvents(events).setTotalRecordedEvents(events.size())
                .build();
    }

    @Test
    void OM_15_filterKeepsOnlyAllowlistedKeysIncludingOnEvents() {
        InMemorySpanExporter sink = InMemorySpanExporter.create();
        SpanExporter f = new FilteringSpanExporter(sink);
        Attributes a = Attributes.builder().put("run_id", RUN.toString()).put("authorization", "Bearer x")
                .put("root_cause", "B7_SETTLEMENT_SHORTFALL").put("tool", "get_break").build();
        EventData ev = EventData.create(3, "exception", Attributes.builder().put("token", "eyJ.x.y").put("exception.type", "X").build());
        f.export(List.of(span(a, List.of(ev))));
        SpanData out = sink.getFinishedSpanItems().get(0);
        assertThat(keys(out.getAttributes())).containsExactlyInAnyOrder("run_id", "tool");
        assertThat(keys(out.getEvents().get(0).getAttributes())).containsExactly("exception.type");
    }

    @Test
    void OM_15_statusDescriptionLinksAndErrorTextAreScrubbed() {
        // Security review of 42c0c0f: attributes aren't the only channel; an exception message rides in the status
        // description and the `error` tag, and links carry their own attributes.
        InMemorySpanExporter sink = InMemorySpanExporter.create();
        io.opentelemetry.api.trace.SpanContext other = io.opentelemetry.api.trace.SpanContext.create(
                "0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331", io.opentelemetry.api.trace.TraceFlags.getSampled(),
                io.opentelemetry.api.trace.TraceState.getDefault());
        SpanData s = TestSpanData.builder().setName("t").setKind(SpanKind.SERVER).setStartEpochNanos(1).setEndEpochNanos(2)
                .setHasEnded(true).setStatus(StatusData.create(io.opentelemetry.api.trace.StatusCode.ERROR, "Bearer SLCANARY-leak"))
                .setAttributes(Attributes.builder().put("error", "SLCANARY-leak in message").put("run_id", RUN.toString()).build())
                .setLinks(List.of(io.opentelemetry.sdk.trace.data.LinkData.create(other, Attributes.builder().put("token", "SLCANARY-leak").build())))
                .setTotalRecordedLinks(1).build();
        new FilteringSpanExporter(sink).export(List.of(s));
        SpanData out = sink.getFinishedSpanItems().get(0);
        assertThat(out.getStatus().getStatusCode()).isEqualTo(io.opentelemetry.api.trace.StatusCode.ERROR);
        assertThat(out.getStatus().getDescription()).isEmpty();
        assertThat(keys(out.getAttributes())).containsExactly("run_id");
        assertThat(out.getLinks()).hasSize(1);
        assertThat(out.getLinks().get(0).getAttributes().isEmpty()).isTrue();
        assertThat(out.toString()).doesNotContain("SLCANARY");
    }

    @Test
    void OM_15_rawRequestUrlIsNotAllowlisted() {
        // leakage-auditor: http.url is the client-chosen raw path ({tool} is path-controlled); the templated `uri` stays.
        assertThat(FilteringSpanExporter.ALLOWED).doesNotContain("http.url").contains("uri");
    }

    @Test
    void OM_15_everySpanExporterBeanIsWrapped() {
        assertThat(exporters).isNotEmpty().allMatch(e -> e instanceof FilteringSpanExporter);
    }

    @Test
    void OM_15_forbiddenAttributesNeverLeaveAndRealRequestsStayOnTheAllowlist() throws Exception {
        SPANS.reset();
        var s = tracer.nextSpan().name("om15-probe").start();
        for (String k : FORBIDDEN) s.tag(k, "SLCANARY-0000-secret");
        s.tag("run_id", RUN.toString()).end();
        when(pipeline.handle(any())).thenReturn(new ToolResult(200, Contracts.MAPPER.readTree("{}")));
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        h.set("Authorization", "Bearer secret.token.value");
        http.postForEntity("/v1/runs/" + RUN + "/tools/get_break", new HttpEntity<>("{\"run_id\":\"" + RUN + "\"}", h), String.class);
        long deadline = System.nanoTime() + 5_000_000_000L;
        while (SPANS.getFinishedSpanItems().size() < 2 && System.nanoTime() < deadline) Thread.sleep(20);
        List<SpanData> spans = SPANS.getFinishedSpanItems();
        assertThat(spans).hasSizeGreaterThanOrEqualTo(2);
        for (SpanData sp : spans) {
            Set<String> k = keys(sp.getAttributes());
            assertThat(k).as(sp.getName()).isSubsetOf(FilteringSpanExporter.ALLOWED);
            assertThat(sp.getAttributes().asMap().toString()).doesNotContain("SLCANARY").doesNotContain("secret.token.value");
        }
        SpanData probe = spans.stream().filter(x -> x.getName().equals("om15-probe")).findFirst().orElseThrow();
        assertThat(keys(probe.getAttributes())).containsExactly("run_id");
    }

    static Set<String> keys(Attributes a) {
        return a.asMap().keySet().stream().map(AttributeKey::getKey).collect(Collectors.toSet());
    }
}
