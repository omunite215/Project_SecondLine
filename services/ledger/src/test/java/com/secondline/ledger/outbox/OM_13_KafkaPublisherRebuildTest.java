package com.secondline.ledger.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Duration;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.UUID;
import java.util.function.Supplier;
import org.apache.kafka.clients.producer.MockProducer;
import org.apache.kafka.clients.producer.Producer;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.apache.kafka.common.serialization.StringSerializer;
import org.junit.jupiter.api.Test;

/**
 * OM-13 · review #99 nit: a producer that dies, and a rebuild that fails (Kafka down: "No resolvable bootstrap urls"),
 * must leave the publisher able to recover on a later publish, never stuck on a closed producer and never escaping as
 * an unchecked exception the relay doesn't count.
 */
class OM_13_KafkaPublisherRebuildTest {

    static MockProducer<String, byte[]> mock() {
        return new MockProducer<>(true, new StringSerializer(), new ByteArraySerializer());
    }

    static OutboxRecord record() {
        UUID ns = UUID.randomUUID();
        return new OutboxRecord(ns, UUID.randomUUID(), 1, "ledger.break_escalated", ns + ":brk_0000F001", "{}");
    }

    @Test
    void OM_13_aFailedRebuildRecoversOnALaterPublish() throws Exception {
        MockProducer<String, byte[]> dead = mock();
        MockProducer<String, byte[]> fresh = mock();
        Deque<Supplier<Producer<String, byte[]>>> script = new ArrayDeque<>();
        script.add(() -> dead);
        script.add(() -> { throw new org.apache.kafka.common.KafkaException("No resolvable bootstrap urls"); });
        script.add(() -> fresh);
        KafkaOutboxPublisher p = new KafkaOutboxPublisher(() -> script.pop().get(), Duration.ofSeconds(2));

        dead.close(); // the producer instance is gone: send() throws IllegalStateException synchronously
        assertThatThrownBy(() -> p.publish(record())).as("a dead producer is a counted publish failure")
                .isInstanceOf(OutboxPublisher.PublishFailed.class);
        assertThatThrownBy(() -> p.publish(record())).as("the rebuild fails: still a counted failure, not an escape")
                .isInstanceOf(OutboxPublisher.PublishFailed.class);

        OutboxRecord r = record();
        p.publish(r);
        assertThat(fresh.history()).hasSize(1);
        assertThat(fresh.history().get(0).key()).as("keyed by ns:aggregate_id").isEqualTo(r.key());
    }
}
