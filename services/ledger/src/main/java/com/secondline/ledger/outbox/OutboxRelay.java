package com.secondline.ledger.outbox;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * OM-13 transactional-outbox relay (§12, ADR-004, T-SWE-03). Each drain is one transaction:
 * <ol>
 *   <li>{@code pg_try_advisory_xact_lock}: one active drainer across ledger instances;</li>
 *   <li>the oldest unpublished rows {@code FOR UPDATE} (no SKIP LOCKED: the leader lock already excludes other
 *       drainers, and skipping a row someone else locked would let a later event of its run overtake it);</li>
 *   <li>per row, in seq order: publish (broker ack), then stamp {@code published_at} (once; V008 trigger).</li>
 * </ol>
 * Per-break order (review #99): records are keyed {@code ns:aggregate_id}. A break's outbox rows are inserted while
 * its {@code FOR UPDATE} is held, so their seq order is their commit order (see
 * {@link com.secondline.ledger.actions.OutboxWriter}). A failed publish stops the batch, so no later event overtakes an
 * earlier one; rows already stamped commit. A crash between publish and stamp republishes on the next drain:
 * at-least-once, consumers dedupe by event_id (§12). A poison event (failed publish, or an envelope that isn't a
 * ledger.events envelope) stalls the relay (fail closed, never skipped: skipping would break per-break order and needs
 * an ADR); it is logged at ERROR after repeated failures and shows as a growing oldest_unpublished_age.
 */
public class OutboxRelay {
    private static final Logger log = LoggerFactory.getLogger(OutboxRelay.class);
    /** Two-int advisory key space: never collides with the receipt chain's bigint per-run locks (ReceiptWriter). */
    private static final int LOCK_CLASS = 1313;
    private static final int LOCK_RELAY = 1;
    static final int STUCK_AFTER = 5;
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    /** failedAt's seq for a drain that aborted before it reached a row (DB error, …): consecutive aborts are counted. */
    private static final long ABORTED = Long.MIN_VALUE;

    private final JdbcClient jdbc;
    private final TransactionTemplate tx;
    private final OutboxPublisher publisher;
    private final int batch;
    private final Duration maxBackoff;
    private final Duration maxDrain;
    private final OutboxMetrics metrics;
    private volatile long skipUntilNanos;
    private volatile Duration backoff = Duration.ZERO;
    private long failingSeq = -1;
    private int failingCount;

    public OutboxRelay(JdbcClient jdbc, TransactionTemplate tx, OutboxPublisher publisher, int batch, Duration maxBackoff,
                       Duration maxDrain, OutboxMetrics metrics) {
        this.jdbc = jdbc;
        this.tx = tx;
        this.publisher = publisher;
        this.batch = batch;
        this.maxBackoff = maxBackoff;
        this.maxDrain = maxDrain;
        this.metrics = metrics;
    }

    /** The scheduler's entry point: honours the backoff after a failed drain. */
    public void tick() {
        if (System.nanoTime() < skipUntilNanos) return;
        try {
            drainOnce();
        } catch (RuntimeException e) {
            // Rolled back: any stamps of this batch are undone and those events go out again (at-least-once).
            log.warn("outbox drain aborted and rolled back", e);
            failedAt(ABORTED); // review #99: repeated aborts reach the STUCK ERROR like a repeated publish failure
        }
    }

    /** One drain; returns how many events were published and stamped. */
    public synchronized int drainOnce() {
        long deadline = System.nanoTime() + maxDrain.toNanos();
        long[] stoppedAt = {-1};
        Integer n = tx.execute(s -> {
            Boolean leader = jdbc.sql("SELECT pg_try_advisory_xact_lock(?, ?)").params(LOCK_CLASS, LOCK_RELAY).query(Boolean.class).single();
            if (!Boolean.TRUE.equals(leader)) return 0; // another instance is draining
            List<Row> rows = jdbc.sql("""
                            SELECT ns, event_id, seq, event_type, aggregate_id, envelope FROM ledger.outbox_events
                            WHERE published_at IS NULL ORDER BY seq LIMIT ? FOR UPDATE""")
                    .param(batch)
                    .query((rs, i) -> new Row(rs.getObject("ns", UUID.class), rs.getObject("event_id", UUID.class), rs.getLong("seq"),
                            rs.getString("event_type"), rs.getString("aggregate_id"), rs.getString("envelope")))
                    .list();
            int published = 0;
            for (Row row : rows) {
                if (System.nanoTime() > deadline) break; // bounded transaction: the rest goes in the next drain
                OutboxRecord r;
                try {
                    r = record(row);
                } catch (PoisonRow e) {
                    // Fail closed (review #99): never sent, never skipped; counted like a failed publish so a stall
                    // reaches the STUCK ERROR. Every later event waits behind it.
                    log.warn("outbox event seq={} event_id={} can't be published; batch stopped: {}", row.seq(), row.eventId(), e.getMessage());
                    stoppedAt[0] = row.seq();
                    return published;
                }
                try {
                    publisher.publish(r);
                } catch (OutboxPublisher.PublishFailed e) {
                    Throwable cause = e.getCause() == null ? e : e.getCause();
                    log.warn("outbox publish failed at seq={} event_id={}; batch stopped: {}: {}", r.seq(), r.eventId(),
                            cause.getClass().getName(), cause.getMessage());
                    stoppedAt[0] = r.seq();
                    return published;
                }
                int stamped = jdbc.sql("UPDATE ledger.outbox_events SET published_at = now() WHERE ns = ? AND event_id = ?")
                        .params(r.ns(), r.eventId()).update();
                if (stamped != 1) throw new IllegalStateException("outbox row vanished while locked: seq=" + r.seq());
                published++;
            }
            return published;
        });
        if (stoppedAt[0] >= 0) failedAt(stoppedAt[0]);
        else succeeded();
        return n == null ? 0 : n;
    }

    private record Row(UUID ns, UUID eventId, long seq, String eventType, String aggregateId, String envelope) {}

    /** A row that can never be published as it stands (review #99): the relay stalls on it rather than skip it. */
    static final class PoisonRow extends RuntimeException {
        PoisonRow(String message) {
            super(message);
        }
    }

    /**
     * Fail closed before anything is sent: the envelope must be a ledger.events envelope (contract schema), and the
     * row's aggregate_id, which becomes the Kafka key, must be the envelope's.
     */
    private static OutboxRecord record(Row row) {
        JsonNode env;
        try {
            env = CanonicalJson.parse(row.envelope());
        } catch (RuntimeException e) {
            throw new PoisonRow("envelope is not strict JSON");
        }
        if (!SCHEMAS.validate("events/envelope.schema.json", env).isEmpty()) {
            throw new PoisonRow("envelope does not match events/envelope.schema.json");
        }
        if (row.aggregateId() == null || row.aggregateId().isBlank() || !row.aggregateId().equals(env.path("aggregate_id").asText())) {
            throw new PoisonRow("aggregate_id is blank or differs from the envelope's");
        }
        return new OutboxRecord(row.ns(), row.eventId(), row.seq(), row.eventType(), row.ns() + ":" + row.aggregateId(), row.envelope());
    }

    private void failedAt(long seq) {
        if (seq == failingSeq) failingCount++;
        else {
            failingSeq = seq;
            failingCount = 1;
        }
        if (failingCount == STUCK_AFTER) {
            log.error("outbox relay stuck: seq={} failed {} times in a row; every later event waits behind it", seq, failingCount);
        }
        failed();
    }

    private void failed() {
        metrics.failures.increment();
        Duration next = backoff.isZero() ? Duration.ofMillis(250) : backoff.multipliedBy(2);
        backoff = next.compareTo(maxBackoff) > 0 ? maxBackoff : next;
        skipUntilNanos = System.nanoTime() + backoff.toNanos();
    }

    private void succeeded() {
        backoff = Duration.ZERO;
        skipUntilNanos = 0;
        failingSeq = -1;
        failingCount = 0;
    }

    Duration currentBackoff() {
        return backoff;
    }

    int consecutiveFailures() {
        return failingCount;
    }
}
