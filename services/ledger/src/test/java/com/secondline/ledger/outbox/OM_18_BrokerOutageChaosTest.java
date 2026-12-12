package com.secondline.ledger.outbox;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.contracts.CanonicalJson;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.actions.OM_13_Events;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.kafka.KafkaContainer;

/**
 * OM-18 chaos (§12 rows "consumer outage/backlog" (broker side) and "restart between commit and publish"; T-SWE-03,
 * T-SWE-05), SIMULATED: the real broker container is frozen (docker pause) while the ledger keeps committing.
 * Commits never wait on Kafka; the backlog waits (nothing stamped, nothing lost); after the broker returns, the SAME
 * producer drains it and every break's events arrive in commit order (key ns:aggregate_id, review #99).
 */
class OM_18_BrokerOutageChaosTest {
    static final KafkaContainer KAFKA = new KafkaContainer("apache/kafka:4.4.0").withEnv("KAFKA_HEAP_OPTS", "-Xmx384m -Xms128m");

    @BeforeAll
    static void start() {
        LedgerDb.migrate();
        KAFKA.start();
    }

    @AfterAll
    static void stop() {
        KAFKA.stop();
    }

    @Test
    void OM_18_brokerOutageBuildsABacklogThatDrainsInOrderAfterRecovery() throws Exception {
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE published_at IS NULL");
        UUID[] before = OM_13_Events.committed(3);
        var docker = KAFKA.getDockerClient();
        try (KafkaOutboxPublisher kafka = new KafkaOutboxPublisher(KAFKA.getBootstrapServers(), Duration.ofSeconds(3))) {
            OutboxRelay relay = OM_13_OutboxRelayTest.relay(kafka);
            docker.pauseContainerCmd(KAFKA.getContainerId()).exec();
            try {
                assertThat(relay.drainOnce()).as("nothing is stamped while the broker is down").isZero();
                assertThat(relay.currentBackoff()).isPositive();
                UUID[] during = OM_13_Events.committed(2); // commits do not depend on the broker
                assertThat(OM_13_OutboxRelayTest.pending(before[0])).isEqualTo("3");
                assertThat(OM_13_OutboxRelayTest.pending(during[0])).isEqualTo("2");
                docker.unpauseContainerCmd(KAFKA.getContainerId()).exec();

                long until = System.currentTimeMillis() + 60_000;
                int published = 0;
                while (published < 5 && System.currentTimeMillis() < until) {
                    published += relay.drainOnce();
                    if (published < 5) Thread.sleep(250);
                }
                assertThat(published).as("the same producer drains the backlog after recovery").isEqualTo(5);
                assertThat(OM_13_OutboxRelayTest.pending(before[0])).isEqualTo("0");
                assertThat(OM_13_OutboxRelayTest.pending(during[0])).isEqualTo("0");
                assertThat(relay.currentBackoff()).isZero();

                // ledger.events is keyed ns:aggregate_id (review #99): order holds per break, in commit order
                Map<String, List<String>> expected = byKey(before[0]);
                expected.putAll(byKey(during[0]));
                assertThat(consume(5)).as("every break's events, in commit order, once").isEqualTo(expected);
            } finally {
                if (Boolean.TRUE.equals(docker.inspectContainerCmd(KAFKA.getContainerId()).exec().getState().getPaused())) {
                    docker.unpauseContainerCmd(KAFKA.getContainerId()).exec();
                }
            }
        }
    }

    /** The committed outbox rows of one ns as the topic should hold them: by record key ns:aggregate_id, in seq order. */
    static Map<String, List<String>> byKey(UUID ns) {
        Map<String, List<String>> out = new LinkedHashMap<>();
        org.springframework.jdbc.core.simple.JdbcClient.create(com.secondline.ledger.LedgerDb.app())
                .sql("SELECT ns::text || ':' || aggregate_id, event_id::text FROM ledger.outbox_events WHERE ns = ? ORDER BY seq").param(ns)
                .query((rs, i) -> new String[] {rs.getString(1), rs.getString(2)}).list()
                .forEach(r -> out.computeIfAbsent(r[0], k -> new ArrayList<>()).add(r[1]));
        return out;
    }

    /** event_ids by record key (ns:aggregate_id), in topic order; at-least-once, so a duplicate would show up here. */
    static Map<String, List<String>> consume(int n) {
        Map<String, List<String>> got = new LinkedHashMap<>();
        List<String> all = new ArrayList<>();
        try (KafkaConsumer<String, byte[]> c = new KafkaConsumer<>(Map.of(
                ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers(),
                ConsumerConfig.GROUP_ID_CONFIG, "om18-test-" + UUID.randomUUID(),
                ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest"), new StringDeserializer(), new ByteArrayDeserializer())) {
            c.subscribe(List.of(KafkaOutboxPublisher.TOPIC));
            long until = System.currentTimeMillis() + 30_000;
            while (all.size() < n && System.currentTimeMillis() < until) {
                c.poll(Duration.ofMillis(500)).forEach(r -> {
                    String id = CanonicalJson.parse(new String(r.value(), StandardCharsets.UTF_8)).get("event_id").asText();
                    all.add(id);
                    got.computeIfAbsent(r.key(), k -> new ArrayList<>()).add(id);
                });
            }
        }
        assertThat(all).as("each event once (the relay stamped after the ack; no republish here)").hasSize(n).doesNotHaveDuplicates();
        return got;
    }
}
