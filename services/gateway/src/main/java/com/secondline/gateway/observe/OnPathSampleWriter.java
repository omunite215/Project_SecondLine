package com.secondline.gateway.observe;

import com.fasterxml.jackson.databind.node.ObjectNode;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * OM-17, SH-06 decision (h): writes on-path samples to the ledger off the request thread, after the response, so the
 * write is never inside the measured span. One worker and a bounded queue: a full queue drops the sample
 * (gateway.onpath_sample_dropped) rather than slowing a call. A failed write is retried with exponential backoff
 * (gateway.onpath_sample_retried; safe, the ledger is idempotent by request_id), because a failed POST is likeliest when
 * the ledger is slow, i.e. in the p99 tail (review #110). {@link Rejected} (schema failure, a 4xx) is not retried. What
 * still fails is gateway.onpath_sample_missed and audit-logged. Nothing here changes a response. The completeness rule
 * that H2(3) applies (samples joined to decision-log entries on request_id per run) is in the SH-06 handoff.
 */
public final class OnPathSampleWriter implements OnPathSampleSink, AutoCloseable {
    private static final Logger AUDIT = LoggerFactory.getLogger("audit");

    private final OnPathSampleSink downstream;
    private final MeterRegistry meters;
    private final ThreadPoolExecutor worker;
    private final java.time.Duration drain;
    private final int attempts;
    private final java.time.Duration backoff;

    /** A refusal that retrying cannot fix (the sample fails its schema, or the ledger answered 4xx). */
    public static final class Rejected extends RuntimeException {
        public Rejected(String message) {
            super(message);
        }
    }

    public OnPathSampleWriter(OnPathSampleSink downstream, MeterRegistry meters, int capacity) {
        this(downstream, meters, capacity, java.time.Duration.ofSeconds(5));
    }

    OnPathSampleWriter(OnPathSampleSink downstream, MeterRegistry meters, int capacity, java.time.Duration drain) {
        this(downstream, meters, capacity, drain, 5, java.time.Duration.ofMillis(100)); // 100+200+400+800 ms between tries
    }

    OnPathSampleWriter(OnPathSampleSink downstream, MeterRegistry meters, int capacity, java.time.Duration drain,
            int attempts, java.time.Duration backoff) {
        if (attempts < 1) throw new IllegalArgumentException("attempts must be >= 1");
        this.attempts = attempts;
        this.backoff = backoff;
        this.drain = drain;
        this.downstream = downstream;
        this.meters = meters;
        this.worker = new ThreadPoolExecutor(1, 1, 0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(capacity), r -> {
            Thread t = new Thread(r, "onpath-sample-writer");
            t.setDaemon(true);
            return t;
        }, new ThreadPoolExecutor.AbortPolicy());
    }

    @Override
    public void submit(UUID ns, ObjectNode sample) {
        try {
            worker.execute(() -> write(ns, sample));
        } catch (RejectedExecutionException full) {
            meters.counter("gateway.onpath_sample_dropped").increment();
        }
    }

    private void write(UUID ns, ObjectNode sample) {
        long wait = backoff.toMillis();
        for (int attempt = 1; ; attempt++) {
            try {
                downstream.submit(ns, sample);
                return;
            } catch (Rejected e) {
                break;
            } catch (RuntimeException e) {
                if (attempt >= attempts || Thread.currentThread().isInterrupted()) break;
            }
            meters.counter("gateway.onpath_sample_retried").increment();
            try {
                Thread.sleep(wait);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt(); // shutdown ran out of drain time: this one is missed
                break;
            }
            wait *= 2;
        }
        meters.counter("gateway.onpath_sample_missed").increment();
        AUDIT.error("onpath sample not recorded request_id={}", sample.path("request_id").asText("?"));
    }

    /**
     * Drains what is queued (up to 5 s) and stops; later submissions count as dropped. Samples still queued when the
     * drain runs out count as dropped too, and the in-flight one fails into missed, so written + dropped + missed is
     * every sample (the completeness H2(3) reports).
     */
    @Override
    public void close() {
        worker.shutdown();
        try {
            if (!worker.awaitTermination(drain.toMillis(), TimeUnit.MILLISECONDS)) stopNow();
        } catch (InterruptedException e) {
            stopNow();
            Thread.currentThread().interrupt();
        }
    }

    private void stopNow() {
        int lost = worker.shutdownNow().size();
        if (lost > 0) meters.counter("gateway.onpath_sample_dropped").increment(lost);
        try {
            worker.awaitTermination(1, TimeUnit.SECONDS); // let the interrupted write record its miss
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
