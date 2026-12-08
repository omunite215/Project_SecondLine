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
 * (gateway.onpath_sample_dropped) rather than slowing a call; a failed write is gateway.onpath_sample_missed and audit-
 * logged. Neither changes any response. H2(3) reports both counters next to the samples (completeness).
 */
public final class OnPathSampleWriter implements OnPathSampleSink, AutoCloseable {
    private static final Logger AUDIT = LoggerFactory.getLogger("audit");

    private final OnPathSampleSink downstream;
    private final MeterRegistry meters;
    private final ThreadPoolExecutor worker;
    private final java.time.Duration drain;

    public OnPathSampleWriter(OnPathSampleSink downstream, MeterRegistry meters, int capacity) {
        this(downstream, meters, capacity, java.time.Duration.ofSeconds(5));
    }

    OnPathSampleWriter(OnPathSampleSink downstream, MeterRegistry meters, int capacity, java.time.Duration drain) {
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
        try {
            downstream.submit(ns, sample);
        } catch (RuntimeException e) {
            meters.counter("gateway.onpath_sample_missed").increment();
            AUDIT.error("onpath sample not recorded request_id={}", sample.path("request_id").asText("?"));
        }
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
