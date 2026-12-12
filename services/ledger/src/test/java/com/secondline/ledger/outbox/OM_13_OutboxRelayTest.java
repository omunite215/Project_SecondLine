package com.secondline.ledger.outbox;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.secondline.contracts.CanonicalJson;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.actions.OM_13_Events;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * OM-13 (§12, ADR-004, T-SWE-03, REQ-008): the relay publishes every committed event at least once, in commit order,
 * stamps each one only after the publisher returned, and a crash between publish and stamp republishes on restart.
 * Runs as ledger_app (the service role): FOR UPDATE works through its UPDATE(published_at) grant only.
 */
class OM_13_OutboxRelayTest {
    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    /** The outbox is shared by every test class in this JVM: start each test with nothing pending. */
    @BeforeEach
    void drainOthers() throws Exception {
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE published_at IS NULL");
    }

    static OutboxRelay relay(OutboxPublisher p) {
        return relay(p, new SimpleMeterRegistry());
    }

    static OutboxRelay relay(OutboxPublisher p, SimpleMeterRegistry meters) {
        return relay(p, meters, Duration.ofSeconds(20));
    }

    static OutboxRelay relay(OutboxPublisher p, SimpleMeterRegistry meters, Duration maxDrain) {
        var ds = app();
        JdbcClient jdbc = JdbcClient.create(ds);
        return new OutboxRelay(jdbc, new TransactionTemplate(new DataSourceTransactionManager(ds)), p, 100,
                Duration.ofSeconds(30), maxDrain, new OutboxMetrics(jdbc, meters));
    }

    /** Remembers every event it was handed; the hook decides what happens after the "send". */
    static final class Recording implements OutboxPublisher {
        final List<OutboxRecord> sent = new CopyOnWriteArrayList<>();
        volatile Hook hook = (r, n) -> {};

        interface Hook {
            void after(OutboxRecord r, int n) throws PublishFailed;
        }

        @Override
        public void publish(OutboxRecord r) throws PublishFailed {
            sent.add(r);
            hook.after(r, sent.size());
        }

        Set<UUID> ids() {
            Set<UUID> out = new HashSet<>();
            sent.forEach(r -> out.add(r.eventId()));
            return out;
        }
    }

    static String pending(UUID ns) throws Exception {
        return query(app(), "SELECT count(*)::text FROM ledger.outbox_events WHERE ns = ? AND published_at IS NULL", ns);
    }

    static List<UUID> committedIds(UUID ns) throws Exception {
        List<UUID> out = new ArrayList<>();
        for (String s : query(app(), "SELECT string_agg(event_id::text, ',' ORDER BY seq) FROM ledger.outbox_events WHERE ns = ?", ns).split(",")) {
            out.add(UUID.fromString(s));
        }
        return out;
    }

    @Test
    void OM_13_publishesEveryCommittedEventInOrderAndStampsIt() throws Exception {
        UUID[] nr = OM_13_Events.committed(3);
        Recording p = new Recording();
        assertThat(relay(p).drainOnce()).isEqualTo(3);
        assertThat(p.sent.stream().map(OutboxRecord::eventId).toList()).isEqualTo(committedIds(nr[0]));
        assertThat(pending(nr[0])).isEqualTo("0");
        OutboxRecord first = p.sent.get(0);
        assertThat(first.ns()).isEqualTo(nr[0]);
        assertThat(first.key()).as("the Kafka key: one break's events stay in order (review #99)").isEqualTo(nr[0] + ":brk_0000F001");
        assertThat(CanonicalJson.parse(first.envelope()).get("event_id").asText()).isEqualTo(first.eventId().toString());
        assertThat(relay(p).drainOnce()).as("nothing left; a stamped event is never sent again").isZero();
        assertThat(p.sent).hasSize(3);
    }

    /** T-SWE-03: the process dies after the broker took an event and before the stamp committed. */
    @Test
    void T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything() throws Exception {
        UUID[] nr = OM_13_Events.committed(4);
        Recording dying = new Recording();
        dying.hook = (r, n) -> {
            if (n == 3) throw new IllegalStateException("killed"); // not a PublishFailed: escapes, the batch rolls back
        };
        assertThatThrownBy(() -> relay(dying).drainOnce()).hasMessageContaining("killed");
        assertThat(dying.sent).hasSize(3);
        assertThat(pending(nr[0])).as("the stamps rolled back with the crash").isEqualTo("4");

        Recording restarted = new Recording();
        assertThat(relay(restarted).drainOnce()).isEqualTo(4);
        Set<UUID> delivered = new HashSet<>(dying.ids());
        delivered.addAll(restarted.ids());
        assertThat(delivered).as("every event_id published at least once").containsExactlyInAnyOrderElementsOf(committedIds(nr[0]));
        assertThat(pending(nr[0])).isEqualTo("0");
    }

    @Test
    void OM_13_failedPublishStopsTheBatchKeepsOrderAndBacksOff() throws Exception {
        UUID[] nr = OM_13_Events.committed(3);
        Recording flaky = new Recording();
        flaky.hook = (r, n) -> {
            if (n == 2) throw new OutboxPublisher.PublishFailed("broker down", null);
        };
        SimpleMeterRegistry meters = new SimpleMeterRegistry();
        OutboxRelay relay = relay(flaky, meters);
        assertThat(relay.drainOnce()).isEqualTo(1);
        assertThat(pending(nr[0])).as("the first stays stamped; the failed one and its successor wait").isEqualTo("2");
        assertThat(relay.currentBackoff()).isPositive();
        assertThat(meters.counter("ledger.outbox.publish_failures").count()).isEqualTo(1.0);

        flaky.hook = (r, n) -> {};
        assertThat(relay.drainOnce()).isEqualTo(2);
        List<UUID> order = committedIds(nr[0]);
        assertThat(flaky.sent.stream().map(OutboxRecord::eventId).toList())
                .as("the retry resends the failed event before its successor").containsExactly(order.get(0), order.get(1), order.get(1), order.get(2));
        assertThat(relay.currentBackoff()).isZero();
    }

    /** Two ledger instances: while one drains, the other gets nothing (one active drainer keeps per-run order). */
    @Test
    void OM_13_twoRelaysNeverPublishTheSameRowConcurrently() throws Exception {
        UUID[] nr = OM_13_Events.committed(2);
        CountDownLatch inside = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        Recording slow = new Recording();
        slow.hook = (r, n) -> {
            inside.countDown();
            try {
                release.await(10, TimeUnit.SECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        };
        var pool = java.util.concurrent.Executors.newSingleThreadExecutor();
        try {
            var first = pool.submit(() -> relay(slow).drainOnce());
            assertThat(inside.await(10, TimeUnit.SECONDS)).isTrue();
            Recording other = new Recording();
            assertThat(relay(other).drainOnce()).isZero();
            assertThat(other.sent).isEmpty();
            release.countDown();
            assertThat(first.get(10, TimeUnit.SECONDS)).isEqualTo(2);
        } finally {
            release.countDown();
            pool.shutdownNow();
        }
        assertThat(slow.ids()).containsExactlyInAnyOrderElementsOf(committedIds(nr[0]));
    }

    @Test
    void OM_13_metricsReportBacklogAndOldestAge() throws Exception {
        SimpleMeterRegistry meters = new SimpleMeterRegistry();
        OutboxRelay relay = relay(new Recording(), meters);
        assertThat(meters.get("ledger.outbox.backlog").gauge().value()).isZero();
        OM_13_Events.committed(2);
        exec(superuser(), "UPDATE ledger.outbox_events SET created_at = now() - interval '90 seconds' WHERE published_at IS NULL");
        assertThat(meters.get("ledger.outbox.backlog").gauge().value()).isEqualTo(2.0);
        assertThat(meters.get("ledger.outbox.oldest_unpublished_age").gauge().value()).isGreaterThanOrEqualTo(90.0);
        relay.drainOnce();
        assertThat(meters.get("ledger.outbox.backlog").gauge().value()).isZero();
        assertThat(meters.get("ledger.outbox.oldest_unpublished_age").gauge().value()).isZero();
    }

    /** A poison event: the relay never skips it (order), and says so loudly after repeated failures. */
    @Test
    void OM_13_repeatedFailureOnOneEventIsCountedAndNeverSkipped() throws Exception {
        UUID[] nr = OM_13_Events.committed(2);
        Recording poison = new Recording();
        poison.hook = (r, n) -> {
            throw new OutboxPublisher.PublishFailed("too large", new IllegalArgumentException("RecordTooLarge"));
        };
        OutboxRelay relay = relay(poison);
        for (int i = 0; i < OutboxRelay.STUCK_AFTER; i++) assertThat(relay.drainOnce()).isZero();
        assertThat(relay.consecutiveFailures()).isEqualTo(OutboxRelay.STUCK_AFTER);
        assertThat(poison.ids()).as("only the first event was ever tried").containsExactly(committedIds(nr[0]).get(0));
        assertThat(pending(nr[0])).isEqualTo("2");
    }

    /** A copy of the ns's first committed envelope for another run and version of the same break (review #99). */
    static void insertForAnotherRun(UUID ns, String aggregateIdColumn, java.util.function.UnaryOperator<ObjectNode> edit) throws Exception {
        ObjectNode env = (ObjectNode) CanonicalJson.parse(query(app(),
                "SELECT envelope FROM ledger.outbox_events WHERE ns = ? ORDER BY seq LIMIT 1", ns));
        UUID eventId = UUID.randomUUID();
        env.put("event_id", eventId.toString()).put("run_id", UUID.randomUUID().toString()).put("aggregate_version", 2);
        env = edit.apply(env);
        exec(app(), "INSERT INTO ledger.outbox_events (ns, event_id, event_type, aggregate_id, aggregate_version, envelope, payload)"
                + " VALUES (?, ?, ?, ?, 2, ?, '{}')", ns, eventId, env.path("event_type").asText("ledger.break_escalated"),
                aggregateIdColumn, CanonicalJson.canonicalize(env));
    }

    /** Review #99: keyed by break, not run, so a break's events from two runs in one ns share a key (one partition). */
    @Test
    void OM_13_oneBreaksEventsShareTheirKeyAcrossRuns() throws Exception {
        UUID[] nr = OM_13_Events.committed(1);
        insertForAnotherRun(nr[0], "brk_0000F001", e -> e);
        Recording p = new Recording();
        assertThat(relay(p).drainOnce()).isEqualTo(2);
        assertThat(p.sent).extracting(r -> CanonicalJson.parse(r.envelope()).get("run_id").asText()).doesNotHaveDuplicates();
        assertThat(p.sent).extracting(OutboxRecord::key).containsOnly(nr[0] + ":brk_0000F001");
    }

    /** Fail closed: a row whose envelope isn't a ledger.events envelope is a poison row: never sent, never skipped,
     *  counted toward STUCK like a failed publish (review #99). */
    @Test
    void OM_13_schemaInvalidEnvelopeStallsTheRelayCountedAndNeverSkipped() throws Exception {
        UUID[] nr = OM_13_Events.committed(1);
        relay(new Recording()).drainOnce(); // the valid one is out
        insertForAnotherRun(nr[0], "brk_0000F001", e -> { e.remove("payload_hash"); return e; });
        Recording p = new Recording();
        OutboxRelay relay = relay(p);
        for (int i = 0; i < OutboxRelay.STUCK_AFTER; i++) assertThat(relay.drainOnce()).isZero();
        assertThat(relay.consecutiveFailures()).as("reaches the STUCK ERROR").isEqualTo(OutboxRelay.STUCK_AFTER);
        assertThat(p.sent).isEmpty();
        assertThat(pending(nr[0])).isEqualTo("1");
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE ns = ? AND published_at IS NULL", nr[0]); // don't poison later tests
    }

    /** Fail closed: the key comes from the row's aggregate_id; one that disagrees with the envelope's never goes out. */
    @Test
    void OM_13_aggregateIdDisagreeingWithTheEnvelopeStalls() throws Exception {
        UUID[] nr = OM_13_Events.committed(1);
        relay(new Recording()).drainOnce();
        insertForAnotherRun(nr[0], "brk_0000F999", e -> e);
        Recording p = new Recording();
        OutboxRelay relay = relay(p);
        assertThat(relay.drainOnce()).isZero();
        assertThat(relay.consecutiveFailures()).isEqualTo(1);
        assertThat(p.sent).isEmpty();
        assertThat(pending(nr[0])).isEqualTo("1");
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE ns = ? AND published_at IS NULL", nr[0]);
    }

    /** A drain is a bounded transaction: past its time budget the rest waits for the next drain. */
    @Test
    void OM_13_drainStopsAtItsTimeBudget() throws Exception {
        UUID[] nr = OM_13_Events.committed(2);
        Recording p = new Recording();
        assertThat(relay(p, new SimpleMeterRegistry(), Duration.ZERO).drainOnce()).isZero();
        assertThat(pending(nr[0])).isEqualTo("2");
        assertThat(relay(p).drainOnce()).isEqualTo(2);
    }

    @Test
    void OM_13_fatalProducerErrorsAreRecognised() {
        assertThat(KafkaOutboxPublisher.fatal(new org.apache.kafka.common.errors.TopicAuthorizationException("t"))).isTrue();
        assertThat(KafkaOutboxPublisher.fatal(new org.apache.kafka.common.errors.OutOfOrderSequenceException("s"))).isTrue();
        assertThat(KafkaOutboxPublisher.fatal(new org.apache.kafka.common.errors.TimeoutException("slow"))).isFalse();
    }

    /** V008: the service may stamp an event once; a stamped event can't be unstamped or deleted. */
    @Test
    void OM_13_aStampIsFinal() throws Exception {
        UUID[] nr = OM_13_Events.committed(1);
        relay(new Recording()).drainOnce();
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.outbox_events SET published_at = NULL WHERE ns = ?", nr[0]))
                .hasMessageContaining("published once");
        assertThatThrownBy(() -> exec(app(), "DELETE FROM ledger.outbox_events WHERE ns = ?", nr[0]))
                .hasMessageContaining("permission denied");
    }
}
