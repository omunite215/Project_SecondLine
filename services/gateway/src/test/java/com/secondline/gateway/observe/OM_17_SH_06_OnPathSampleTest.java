package com.secondline.gateway.observe;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.SchemaRegistry;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

/**
 * OM-17, SH-06 decisions (c) and (h), §13 H2(3): every tool call with a verified run yields one raw on-path sample, the
 * very measurement the gateway.onpath histogram records (boundaries unchanged), with the ledger time inside it, written
 * after the response and never able to change one.
 */
class OM_17_SH_06_OnPathSampleTest {
    static final UUID NS = UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final UUID RUN = UUID.fromString("22222222-2222-4222-8222-222222222222");
    static final Clock CLOCK = Clock.fixed(Instant.parse("2026-12-08T10:00:00.123Z"), ZoneOffset.UTC);
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    record Sent(UUID ns, ObjectNode sample) {}

    static final class Capture implements OnPathSampleSink {
        final List<Sent> sent = new CopyOnWriteArrayList<>();

        @Override
        public void submit(UUID ns, ObjectNode sample) {
            sent.add(new Sent(ns, sample));
        }
    }

    final SimpleMeterRegistry meters = new SimpleMeterRegistry();
    final Capture sink = new Capture();
    final OnPathFilter filter = new OnPathFilter(meters, sink, CLOCK);

    MockHttpServletResponse call(String tool, boolean verified, long ledgerNanos, long logNanos) throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest("POST", "/v1/runs/" + RUN + "/tools/" + tool);
        MockHttpServletResponse res = new MockHttpServletResponse();
        filter.doFilter(req, res, (rq, rs) -> {
            OnPathContext.requestId(UUID.fromString("33333333-3333-4333-8333-333333333333"));
            if (verified) {
                OnPathContext.verified(NS, RUN, "full");
                rq.setAttribute(OnPathFilter.CONTROLS, "full"); // as ToolController does for a verified run
            }
            spend(ledgerNanos); // a real ledger call takes the time it reports, inside the span
            OnPathContext.addLedger(ledgerNanos);
            spend(logNanos);
            OnPathContext.addDecisionLog(logNanos);
            ((MockHttpServletResponse) rs).setStatus(200);
        });
        return res;
    }

    static void spend(long nanos) {
        long until = System.nanoTime() + nanos;
        while (System.nanoTime() < until) Thread.onSpinWait();
    }

    static String ms(long nanos) {
        return new BigDecimal(nanos).movePointLeft(6).setScale(3, RoundingMode.DOWN).toPlainString();
    }

    @Test
    void OM_17_SH_06_h_one_verified_call_is_one_sample_equal_to_the_histograms_measurement() throws Exception {
        call("read_trade", true, 0, 0);
        assertThat(sink.sent).hasSize(1);
        Sent s = sink.sent.get(0);
        assertThat(s.ns()).isEqualTo(NS);
        assertThat(SCHEMAS.validate("runs/onpath_sample.schema.json", s.sample())).isEmpty();
        Timer t = meters.find("gateway.onpath").tag("tool", "read_trade").tag("controls", "full").timer();
        assertThat(t).isNotNull();
        assertThat(t.count()).isEqualTo(1);
        assertThat(s.sample().get("onpath_ms").asText()).isEqualTo(ms((long) t.totalTime(TimeUnit.NANOSECONDS)));
        assertThat(s.sample().get("request_id").asText()).isEqualTo("33333333-3333-4333-8333-333333333333");
        assertThat(s.sample().get("run_id").asText()).isEqualTo(RUN.toString());
        assertThat(s.sample().get("tool").asText()).isEqualTo("read_trade");
        assertThat(s.sample().get("http_status").asInt()).isEqualTo(200);
        assertThat(s.sample().get("at").asText()).isEqualTo("2026-12-08T10:00:00.123Z");
    }

    @Test
    void OM_17_SH_06_c_ledger_and_decision_log_time_are_carried_and_inside_the_span() throws Exception {
        call("propose_adjustment", true, 1_250_000, 500_000);
        JsonNode s = sink.sent.get(0).sample();
        assertThat(s.get("ledger_ms").asText()).isEqualTo("1.250");
        assertThat(s.get("decision_log_ms").asText()).isEqualTo("0.500");
        BigDecimal onpath = new BigDecimal(s.get("onpath_ms").asText());
        assertThat(onpath.compareTo(new BigDecimal("1.750"))).isGreaterThanOrEqualTo(0);
    }

    @Test
    void OM_17_SH_06_a_call_without_a_verified_run_has_no_sample_but_is_still_timed() throws Exception {
        call("read_trade", false, 0, 0);
        assertThat(sink.sent).isEmpty();
        assertThat(meters.find("gateway.onpath").tag("controls", "none").timer()).isNotNull();
    }

    @Test
    void OM_17_SH_06_the_context_never_leaks_into_the_next_request_or_outside_one() throws Exception {
        call("read_trade", true, 7_000_000, 0);
        assertThat(OnPathContext.active()).isFalse();
        OnPathContext.addLedger(1); // outside a tool call: a no-op, never a crash
        call("read_trade", false, 0, 0);
        assertThat(sink.sent).hasSize(1);
    }

    @Test
    void OM_17_SH_06_a_failing_sink_never_changes_the_response() throws Exception {
        OnPathFilter broken = new OnPathFilter(meters, (ns, s) -> { throw new IllegalStateException("sink down"); }, CLOCK);
        MockHttpServletRequest req = new MockHttpServletRequest("POST", "/v1/runs/" + RUN + "/tools/read_trade");
        MockHttpServletResponse res = new MockHttpServletResponse();
        broken.doFilter(req, res, (rq, rs) -> {
            OnPathContext.requestId(UUID.randomUUID());
            OnPathContext.verified(NS, RUN, "off");
            ((MockHttpServletResponse) rs).setStatus(200);
        });
        assertThat(res.getStatus()).isEqualTo(200);
        assertThat(meters.counter("gateway.onpath_sample_missed").count()).isEqualTo(1.0);
    }

    // ---- the writer: bounded, off the request thread ---------------------------------------------------------------

    @Test
    void OM_17_SH_06_a_full_queue_drops_and_counts_and_never_blocks_the_caller() throws Exception {
        CountDownLatch hold = new CountDownLatch(1);
        OnPathSampleWriter w = new OnPathSampleWriter((ns, s) -> {
            try {
                hold.await(5, TimeUnit.SECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }, meters, 1);
        try {
            ObjectNode s = com.secondline.contracts.Contracts.MAPPER.createObjectNode();
            long t0 = System.nanoTime();
            for (int i = 0; i < 5; i++) w.submit(NS, s); // 1 running + 1 queued; the rest drop
            assertThat(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - t0)).isLessThan(1000);
            assertThat(meters.counter("gateway.onpath_sample_dropped").count()).isGreaterThanOrEqualTo(3.0);
        } finally {
            hold.countDown();
            w.close();
        }
    }

    @Test
    void OM_17_SH_06_samples_left_at_shutdown_are_counted_never_silently_lost() throws Exception {
        java.util.concurrent.atomic.AtomicInteger written = new java.util.concurrent.atomic.AtomicInteger();
        CountDownLatch never = new CountDownLatch(1);
        OnPathSampleWriter w = new OnPathSampleWriter((ns, s) -> {
            try {
                never.await(); // a stuck ledger
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException("interrupted at shutdown");
            }
            written.incrementAndGet();
        }, meters, 10, java.time.Duration.ofMillis(100));
        ObjectNode s = com.secondline.contracts.Contracts.MAPPER.createObjectNode();
        for (int i = 0; i < 5; i++) w.submit(NS, s);
        w.close();
        double dropped = meters.counter("gateway.onpath_sample_dropped").count();
        double missed = meters.counter("gateway.onpath_sample_missed").count();
        assertThat(dropped + missed + written.get()).isEqualTo(5.0);
    }

    @Test
    void OM_17_SH_06_a_failed_write_is_counted_as_missed() throws Exception {
        CountDownLatch done = new CountDownLatch(1);
        OnPathSampleWriter w = new OnPathSampleWriter((ns, s) -> {
            done.countDown();
            throw new IllegalStateException("ledger down");
        }, meters, 10);
        try {
            w.submit(NS, com.secondline.contracts.Contracts.MAPPER.createObjectNode());
            assertThat(done.await(5, TimeUnit.SECONDS)).isTrue();
            w.close(); // drains
            assertThat(meters.counter("gateway.onpath_sample_missed").count()).isEqualTo(1.0);
        } finally {
            w.close();
        }
    }

    // review #110: a failed POST is likeliest when the ledger is slow, i.e. in the p99 tail; losing it biases the pooled p99
    @Test
    void OM_17_SH_06_h_a_transient_failure_is_retried_until_written_once() throws Exception {
        java.util.concurrent.atomic.AtomicInteger calls = new java.util.concurrent.atomic.AtomicInteger();
        CountDownLatch written = new CountDownLatch(1);
        OnPathSampleWriter w = new OnPathSampleWriter((ns, s) -> {
            if (calls.incrementAndGet() < 3) throw new IllegalStateException("ledger blip");
            written.countDown();
        }, meters, 10, java.time.Duration.ofSeconds(5), 4, java.time.Duration.ofMillis(5));
        try {
            w.submit(NS, com.secondline.contracts.Contracts.MAPPER.createObjectNode());
            assertThat(written.await(5, TimeUnit.SECONDS)).isTrue();
        } finally {
            w.close();
        }
        assertThat(calls.get()).isEqualTo(3);
        assertThat(meters.counter("gateway.onpath_sample_retried").count()).isEqualTo(2.0);
        assertThat(meters.counter("gateway.onpath_sample_missed").count()).isZero();
    }

    @Test
    void OM_17_SH_06_h_a_sample_still_failing_after_every_attempt_is_missed_once() throws Exception {
        java.util.concurrent.atomic.AtomicInteger calls = new java.util.concurrent.atomic.AtomicInteger();
        OnPathSampleWriter w = new OnPathSampleWriter((ns, s) -> {
            calls.incrementAndGet();
            throw new IllegalStateException("ledger down");
        }, meters, 10, java.time.Duration.ofSeconds(5), 4, java.time.Duration.ofMillis(5));
        w.submit(NS, com.secondline.contracts.Contracts.MAPPER.createObjectNode());
        w.close(); // drains
        assertThat(calls.get()).isEqualTo(4);
        assertThat(meters.counter("gateway.onpath_sample_missed").count()).isEqualTo(1.0);
    }

    @Test
    void OM_17_SH_06_h_a_permanent_refusal_is_not_retried() throws Exception {
        java.util.concurrent.atomic.AtomicInteger calls = new java.util.concurrent.atomic.AtomicInteger();
        OnPathSampleWriter w = new OnPathSampleWriter((ns, s) -> {
            calls.incrementAndGet();
            throw new OnPathSampleWriter.Rejected("fails runs/onpath_sample.schema.json");
        }, meters, 10, java.time.Duration.ofSeconds(5), 4, java.time.Duration.ofMillis(5));
        w.submit(NS, com.secondline.contracts.Contracts.MAPPER.createObjectNode());
        w.close();
        assertThat(calls.get()).isEqualTo(1);
        assertThat(meters.counter("gateway.onpath_sample_missed").count()).isEqualTo(1.0);
    }
}
