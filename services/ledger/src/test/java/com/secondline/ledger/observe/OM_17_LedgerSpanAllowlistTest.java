package com.secondline.ledger.observe;

import static org.assertj.core.api.Assertions.assertThat;

import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.trace.SpanKind;
import io.opentelemetry.sdk.resources.Resource;
import io.opentelemetry.sdk.testing.exporter.InMemorySpanExporter;
import io.opentelemetry.sdk.testing.trace.TestSpanData;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.data.StatusData;
import java.util.List;
import org.junit.jupiter.api.Test;

/** OM-17 (OM-15 rules): the ledger's span filter is the gateway's, plus tx_id/decision; kept in step by this test. */
class OM_17_LedgerSpanAllowlistTest {
    @Test
    void OM_17_sameRulesAsTheGateway() {
        assertThat(FilteringSpanExporter.SPAN_NAME).isEqualTo(com.secondline.gateway.observe.FilteringSpanExporter.SPAN_NAME);
        assertThat(FilteringSpanExporter.EVENT_NAME).isEqualTo(com.secondline.gateway.observe.FilteringSpanExporter.EVENT_NAME);
        assertThat(FilteringSpanExporter.ALLOWED).containsAll(com.secondline.gateway.observe.FilteringSpanExporter.ALLOWED);
        assertThat(FilteringSpanExporter.ALLOWED).hasSize(com.secondline.gateway.observe.FilteringSpanExporter.ALLOWED.size() + 2)
                .contains("tx_id", "decision");
    }

    @Test
    void OM_17_ledgerFilterDropsOffListKeysNamesAndResource() {
        InMemorySpanExporter sink = InMemorySpanExporter.create();
        SpanData s = TestSpanData.builder().setName("http post /internal/v1/ns/11111111-1111-4111-8111-111111111111/actions")
                .setKind(SpanKind.SERVER).setStartEpochNanos(1).setEndEpochNanos(2).setHasEnded(true)
                .setStatus(StatusData.create(io.opentelemetry.api.trace.StatusCode.ERROR, "SLCANARY-x"))
                .setResource(Resource.create(Attributes.builder().put("service.name", "ledger").put("host.name", "h").build()))
                .setAttributes(Attributes.builder().put("tx_id", "t").put("db.statement", "SELECT secret").put("root_cause", "B7").build())
                .build();
        new FilteringSpanExporter(sink).export(List.of(s));
        SpanData out = sink.getFinishedSpanItems().get(0);
        assertThat(out.getName()).isEqualTo("span");
        assertThat(out.getAttributes().asMap()).hasSize(1);
        assertThat(out.getResource().getAttributes().asMap()).hasSize(1);
        assertThat(out.toString()).doesNotContain("SLCANARY").doesNotContain("SELECT").doesNotContain("B7");
    }
}
