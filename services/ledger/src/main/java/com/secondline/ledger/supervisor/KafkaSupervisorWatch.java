package com.secondline.ledger.supervisor;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.apache.kafka.clients.admin.ConsumerGroupDescription;
import org.apache.kafka.clients.admin.OffsetSpec;
import org.apache.kafka.clients.admin.TopicDescription;
import org.apache.kafka.clients.consumer.OffsetAndMetadata;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.errors.GroupIdNotFoundException;
import org.apache.kafka.common.errors.UnknownTopicOrPartitionException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * OM-30 (ADR-014 Addendum D). Watches consumer group {@link #GROUP} on the events topic with AdminClient. {@link #poll()}
 * runs on a schedule, never on the commit path; {@link #current()} only reads the cached result.
 * <ul>
 *   <li>HEALTHY: the group has at least one live member and its lag (end offset − committed offset, summed over the
 *   topic's partitions; an uncommitted partition counts from its log start) is ≤ {@code maxLag}.</li>
 *   <li>UNHEALTHY otherwise, and also when the broker can't be read or the last successful poll is older than
 *   {@code staleAfter} (the poller died or hangs). Fail closed: no reading means nobody is known to be watching.</li>
 * </ul>
 * Gauges: {@code ledger.supervisor.live} (1/0) and {@code ledger.supervisor.lag} (events; −1 when unknown).
 */
public final class KafkaSupervisorWatch implements SupervisorHealth, SupervisorDrain, AutoCloseable {
    /** The supervisor's consumer group id: fixed by Addendum D, KG-11's S8 consumer uses it. */
    public static final String GROUP = "sl-supervisor";
    private static final Logger LOG = LoggerFactory.getLogger(KafkaSupervisorWatch.class);
    private static final long CALL_TIMEOUT_MS = 3_000;

    private final Admin admin;
    private final String group;
    private final String topic;
    private final long maxLag;
    private final Duration staleAfter;
    private final Clock clock;
    private final AtomicReference<Reading> last = new AtomicReference<>(Reading.unhealthy("not yet polled"));
    private final AtomicReference<Instant> lastOk = new AtomicReference<>(null);
    private final AtomicLong live = new AtomicLong(0);
    private final AtomicLong lag = new AtomicLong(-1);

    public KafkaSupervisorWatch(String bootstrap, String group, String topic, long maxLag, Duration staleAfter, Clock clock,
                                MeterRegistry meters) {
        Properties p = new Properties();
        p.put(AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrap);
        p.put(AdminClientConfig.REQUEST_TIMEOUT_MS_CONFIG, (int) CALL_TIMEOUT_MS);
        p.put(AdminClientConfig.DEFAULT_API_TIMEOUT_MS_CONFIG, (int) CALL_TIMEOUT_MS);
        p.put(AdminClientConfig.CLIENT_ID_CONFIG, "sl-ledger-supervisor-watch");
        this.admin = Admin.create(p);
        this.group = group;
        this.topic = topic;
        this.maxLag = maxLag;
        this.staleAfter = staleAfter;
        this.clock = clock;
        Gauge.builder("ledger.supervisor.live", live, AtomicLong::doubleValue)
                .description("1 when the supervisor consumer group is live and within the lag bound").register(meters);
        Gauge.builder("ledger.supervisor.lag", lag, AtomicLong::doubleValue)
                .description("events on ledger.events the supervisor has not committed; -1 = unknown").register(meters);
    }

    /** One check of the group. Never throws: a failure is an UNHEALTHY reading. */
    public void poll() {
        Reading r;
        try {
            r = read();
            lastOk.set(clock.instant());
        } catch (Exception x) {
            if (x instanceof InterruptedException) Thread.currentThread().interrupt();
            lag.set(-1);
            r = Reading.unhealthy("watch failed: " + x.getClass().getSimpleName());
        }
        live.set(r.state() == State.HEALTHY ? 1 : 0);
        Reading before = last.getAndSet(r);
        if (before.state() != r.state()) LOG.warn("supervisor watch {} -> {} ({})", before.state(), r.state(), r.reason());
    }

    private Reading read() throws Exception {
        boolean members;
        try {
            ConsumerGroupDescription g = admin.describeConsumerGroups(List.of(group)).describedGroups().get(group)
                    .get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
            members = !g.members().isEmpty();
        } catch (java.util.concurrent.ExecutionException x) {
            if (!(x.getCause() instanceof GroupIdNotFoundException)) throw x;
            members = false; // the group never formed
        }
        long behind = lagOf();
        lag.set(behind);
        if (!members) return Reading.unhealthy("no live member in " + group);
        if (behind > maxLag) return Reading.unhealthy("lag " + behind + " > " + maxLag);
        return Reading.healthy();
    }

    private long lagOf() throws Exception {
        TopicDescription t;
        try {
            t = admin.describeTopics(List.of(topic)).allTopicNames().get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS).get(topic);
        } catch (java.util.concurrent.ExecutionException x) {
            if (x.getCause() instanceof UnknownTopicOrPartitionException) return 0; // nothing published yet
            throw x;
        }
        Map<TopicPartition, OffsetSpec> latest = new HashMap<>();
        Map<TopicPartition, OffsetSpec> earliest = new HashMap<>();
        t.partitions().forEach(pi -> {
            TopicPartition tp = new TopicPartition(topic, pi.partition());
            latest.put(tp, OffsetSpec.latest());
            earliest.put(tp, OffsetSpec.earliest());
        });
        var ends = admin.listOffsets(latest).all().get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
        var starts = admin.listOffsets(earliest).all().get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
        Map<TopicPartition, OffsetAndMetadata> committed = admin.listConsumerGroupOffsets(group).partitionsToOffsetAndMetadata()
                .get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
        long sum = 0;
        for (TopicPartition tp : latest.keySet()) {
            OffsetAndMetadata c = committed.get(tp);
            long from = c != null ? c.offset() : starts.get(tp).offset();
            sum += Math.max(0, ends.get(tp).offset() - from);
        }
        return sum;
    }

    /**
     * Review #126 item 2: snapshot the topic's end offsets now, then wait until the group's committed offsets reach them
     * (a partition the group never committed counts from its earliest offset). Any failure, an unknown topic included,
     * is false: the caller only asks after the run's events were published, so they must be there.
     */
    @Override
    public boolean drainedWithin(Duration timeout) {
        long deadline = System.nanoTime() + timeout.toNanos(); // real elapsed time: the injected clock is for staleness
        try {
            TopicDescription t = admin.describeTopics(List.of(topic)).allTopicNames()
                    .get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS).get(topic);
            Map<TopicPartition, OffsetSpec> latest = new HashMap<>();
            Map<TopicPartition, OffsetSpec> earliest = new HashMap<>();
            t.partitions().forEach(pi -> {
                TopicPartition tp = new TopicPartition(topic, pi.partition());
                latest.put(tp, OffsetSpec.latest());
                earliest.put(tp, OffsetSpec.earliest());
            });
            var target = admin.listOffsets(latest).all().get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
            var starts = admin.listOffsets(earliest).all().get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
            while (true) {
                Map<TopicPartition, OffsetAndMetadata> committed = admin.listConsumerGroupOffsets(group)
                        .partitionsToOffsetAndMetadata().get(CALL_TIMEOUT_MS, TimeUnit.MILLISECONDS);
                boolean done = true;
                for (TopicPartition tp : latest.keySet()) {
                    OffsetAndMetadata c = committed.get(tp);
                    long at = c != null ? c.offset() : starts.get(tp).offset();
                    if (at < target.get(tp).offset()) done = false;
                }
                if (done) return true;
                if (System.nanoTime() - deadline >= 0) return false;
                Thread.sleep(250);
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        } catch (Exception e) {
            LOG.warn("supervisor drain check failed: {}", e.getClass().getSimpleName());
            return false;
        }
    }

    @Override
    public Reading current() {
        Instant ok = lastOk.get();
        Reading r = last.get();
        if (ok != null && clock.instant().isAfter(ok.plus(staleAfter))) {
            return Reading.unhealthy("stale: no successful watch since " + ok);
        }
        return r;
    }

    @Override
    public void close() {
        admin.close(Duration.ofSeconds(2));
    }
}
