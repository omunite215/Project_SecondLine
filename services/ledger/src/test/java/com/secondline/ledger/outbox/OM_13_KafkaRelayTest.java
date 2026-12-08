package com.secondline.ledger.outbox;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.actions.OM_13_Events;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.kafka.KafkaContainer;

/**
 * OM-13 card: commit → outbox → relay → a real Kafka broker (Testcontainers, the compose image). The record is what
 * KG-11 consumes: topic ledger.events, key = ns:aggregate_id (review #99), value = the envelope JCS (schema-valid),
 * header sl-ns (the namespace; not in the envelope).
 */
class OM_13_KafkaRelayTest {
    static final KafkaContainer KAFKA = new KafkaContainer("apache/kafka:4.4.0").withEnv("KAFKA_HEAP_OPTS", "-Xmx384m -Xms128m");

    @BeforeAll
    static void start() throws Exception {
        LedgerDb.migrate();
        KAFKA.start();
    }

    @AfterAll
    static void stop() {
        KAFKA.stop();
    }

    @Test
    void OM_13_eventsReachKafkaKeyedByBreakWithTheEnvelope() throws Exception {
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE published_at IS NULL");
        UUID[] nr = OM_13_Events.committed(2);
        try (KafkaOutboxPublisher kafka = new KafkaOutboxPublisher(KAFKA.getBootstrapServers(), Duration.ofSeconds(20))) {
            assertThat(OM_13_OutboxRelayTest.relay(kafka).drainOnce()).isEqualTo(2);
        }

        List<ConsumerRecord<String, byte[]>> got = new ArrayList<>();
        try (KafkaConsumer<String, byte[]> c = new KafkaConsumer<>(Map.of(
                ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers(),
                ConsumerConfig.GROUP_ID_CONFIG, "om13-test-" + UUID.randomUUID(),
                ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest"), new StringDeserializer(), new ByteArrayDeserializer())) {
            c.subscribe(List.of(KafkaOutboxPublisher.TOPIC));
            long until = System.currentTimeMillis() + 30_000;
            while (got.size() < 2 && System.currentTimeMillis() < until) c.poll(Duration.ofMillis(500)).forEach(got::add);
        }
        assertThat(got).hasSize(2);
        SchemaRegistry schemas = SchemaRegistry.load();
        List<UUID> ids = OM_13_OutboxRelayTest.committedIds(nr[0]);
        for (int i = 0; i < 2; i++) {
            ConsumerRecord<String, byte[]> r = got.get(i);
            JsonNode envelope = CanonicalJson.parse(new String(r.value(), StandardCharsets.UTF_8));
            assertThat(r.key()).as("ns:aggregate_id (review #99)").isEqualTo(nr[0] + ":" + envelope.get("aggregate_id").asText());
            assertThat(schemas.validate("events/envelope.schema.json", envelope)).as(envelope.toString()).isEmpty();
            assertThat(envelope.get("event_id").asText()).as("commit order").isEqualTo(ids.get(i).toString());
            assertThat(new String(r.headers().lastHeader("sl-ns").value(), StandardCharsets.UTF_8)).isEqualTo(nr[0].toString());
            assertThat(new String(r.headers().lastHeader("sl-event-type").value(), StandardCharsets.UTF_8))
                    .isEqualTo(envelope.get("event_type").asText());
        }
        assertThat(OM_13_OutboxRelayTest.pending(nr[0])).isEqualTo("0");
    }

    /** Broker unreachable: nothing stamped, the events wait (no loss, no fail-open), the relay backs off. */
    @Test
    void OM_13_brokerDownLeavesEventsPending() throws Exception {
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE published_at IS NULL");
        UUID[] nr = OM_13_Events.committed(1);
        try (KafkaOutboxPublisher dead = new KafkaOutboxPublisher("127.0.0.1:1", Duration.ofSeconds(2))) {
            OutboxRelay relay = OM_13_OutboxRelayTest.relay(dead);
            assertThat(relay.drainOnce()).isZero();
            assertThat(relay.currentBackoff()).isPositive();
        }
        assertThat(OM_13_OutboxRelayTest.pending(nr[0])).isEqualTo("1");
    }
}
