package com.secondline.ledger.supervisor;

import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.ledger.Services;
import com.secondline.ledger.supervisor.SupervisorHealth.State;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.apache.kafka.common.serialization.StringSerializer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.kafka.KafkaContainer;

/**
 * OM-30 (ADR-014 Addendum D): the ledger's view of the supervisor = consumer group {@code sl-supervisor} on
 * {@code ledger.events}, read with AdminClient off the commit path. Live member + bounded lag = HEALTHY; anything else,
 * including an unreachable broker or a reading gone stale, is UNHEALTHY (fail closed).
 */
class OM_30_KafkaSupervisorWatchTest {
    static final KafkaContainer KAFKA = new KafkaContainer("apache/kafka:4.4.0").withEnv("KAFKA_HEAP_OPTS", "-Xmx384m -Xms128m");

    @BeforeAll
    static void start() {
        KAFKA.start();
    }

    @AfterAll
    static void stop() {
        KAFKA.stop();
    }

    static KafkaSupervisorWatch watch(String bootstrap, String topic, Services.MutableClock clock, SimpleMeterRegistry meters) {
        return new KafkaSupervisorWatch(bootstrap, KafkaSupervisorWatch.GROUP, topic, 5, Duration.ofSeconds(10), clock, meters);
    }

    static void publish(String topic, int n) throws Exception {
        try (KafkaProducer<String, String> p = new KafkaProducer<>(Map.of("bootstrap.servers", KAFKA.getBootstrapServers(),
                "key.serializer", StringSerializer.class.getName(), "value.serializer", StringSerializer.class.getName()))) {
            for (int i = 0; i < n; i++) p.send(new ProducerRecord<>(topic, "k" + i, "{}")).get();
        }
    }

    /** A member of sl-supervisor that polls (and, when {@code commit}, commits) until closed. */
    static final class Member implements AutoCloseable {
        final AtomicBoolean run = new AtomicBoolean(true);
        final Thread thread;

        Member(String topic, boolean commit) {
            thread = new Thread(() -> {
                try (KafkaConsumer<String, String> c = new KafkaConsumer<>(Map.of("bootstrap.servers", KAFKA.getBootstrapServers(),
                        "group.id", KafkaSupervisorWatch.GROUP, "auto.offset.reset", "earliest", "enable.auto.commit", "false",
                        "key.deserializer", StringDeserializer.class.getName(), "value.deserializer", StringDeserializer.class.getName()))) {
                    c.subscribe(List.of(topic));
                    while (run.get()) {
                        if (!c.poll(Duration.ofMillis(200)).isEmpty() && commit) c.commitSync();
                        if (!commit) c.pause(c.assignment()); // joined, never consumes: lag grows
                    }
                }
            });
            thread.start();
        }

        @Override
        public void close() throws InterruptedException {
            run.set(false);
            thread.join(15_000);
        }
    }

    static State pollUntil(KafkaSupervisorWatch w, State want) throws InterruptedException {
        for (int i = 0; i < 60; i++) {
            w.poll();
            if (w.current().state() == want) return want;
            Thread.sleep(500);
        }
        return w.current().state();
    }

    @Test
    void OM_30_noLiveConsumerIsUnhealthy() {
        String topic = "t-" + UUID.randomUUID();
        try (KafkaSupervisorWatch w = watch(KAFKA.getBootstrapServers(), topic, new Services.MutableClock(), new SimpleMeterRegistry())) {
            w.poll();
            assertThat(w.current().state()).isEqualTo(State.UNHEALTHY);
            assertThat(w.current().reason()).contains("no live member");
        }
    }

    @Test
    void OM_30_liveCaughtUpConsumerIsHealthyAndGaugesSayLive() throws Exception {
        String topic = "t-" + UUID.randomUUID();
        publish(topic, 3);
        SimpleMeterRegistry meters = new SimpleMeterRegistry();
        try (Member m = new Member(topic, true);
             KafkaSupervisorWatch w = watch(KAFKA.getBootstrapServers(), topic, new Services.MutableClock(), meters)) {
            assertThat(pollUntil(w, State.HEALTHY)).isEqualTo(State.HEALTHY); // 3 behind is within the bound of 5
            for (int i = 0; i < 60 && meters.get("ledger.supervisor.lag").gauge().value() != 0.0; i++) {
                Thread.sleep(500);
                w.poll(); // until the member has committed what it read
            }
            assertThat(w.current().state()).isEqualTo(State.HEALTHY);
            assertThat(meters.get("ledger.supervisor.live").gauge().value()).isEqualTo(1.0);
            assertThat(meters.get("ledger.supervisor.lag").gauge().value()).isEqualTo(0.0);
        }
    }

    @Test
    void OM_30_liveConsumerLaggingBeyondTheBoundIsUnhealthy() throws Exception {
        String topic = "t-" + UUID.randomUUID();
        SimpleMeterRegistry meters = new SimpleMeterRegistry();
        try (Member m = new Member(topic, false);
             KafkaSupervisorWatch w = watch(KAFKA.getBootstrapServers(), topic, new Services.MutableClock(), meters)) {
            publish(topic, 6); // bound is 5
            assertThat(pollUntil(w, State.UNHEALTHY)).isEqualTo(State.UNHEALTHY);
            for (int i = 0; i < 60 && !w.current().reason().contains("lag"); i++) {
                Thread.sleep(500);
                w.poll();
            }
            assertThat(w.current().reason()).contains("lag 6 > 5");
            assertThat(meters.get("ledger.supervisor.lag").gauge().value()).isEqualTo(6.0);
        }
    }

    /** Review #126 item 2: a wedged member (joined, never commits) is HEALTHY on count lag, but never drains. */
    @Test
    void OM_30_aWedgedMemberLooksHealthyButNeverDrains() throws Exception {
        String topic = "t-" + UUID.randomUUID();
        try (Member m = new Member(topic, false);
             KafkaSupervisorWatch w = watch(KAFKA.getBootstrapServers(), topic, new Services.MutableClock(), new SimpleMeterRegistry())) {
            publish(topic, 3); // within the count bound of 5
            assertThat(pollUntil(w, State.HEALTHY)).isEqualTo(State.HEALTHY);
            assertThat(w.drainedWithin(Duration.ofSeconds(2))).isFalse();
        }
    }

    @Test
    void OM_30_aCommittingMemberDrains() throws Exception {
        String topic = "t-" + UUID.randomUUID();
        publish(topic, 3);
        try (Member m = new Member(topic, true);
             KafkaSupervisorWatch w = watch(KAFKA.getBootstrapServers(), topic, new Services.MutableClock(), new SimpleMeterRegistry())) {
            assertThat(w.drainedWithin(Duration.ofSeconds(30))).isTrue();
        }
    }

    @Test
    void OM_30_unreachableBrokerIsUnhealthyNotAnException() {
        try (KafkaSupervisorWatch w = watch("127.0.0.1:1", "ledger.events", new Services.MutableClock(), new SimpleMeterRegistry())) {
            w.poll();
            assertThat(w.current().state()).isEqualTo(State.UNHEALTHY);
            assertThat(w.current().reason()).contains("watch failed");
        }
    }

    @Test
    void OM_30_neverPolledOrStaleReadingIsUnhealthy() throws Exception {
        String topic = "t-" + UUID.randomUUID();
        Services.MutableClock clock = new Services.MutableClock();
        try (Member m = new Member(topic, true);
             KafkaSupervisorWatch w = watch(KAFKA.getBootstrapServers(), topic, clock, new SimpleMeterRegistry())) {
            assertThat(w.current().state()).isEqualTo(State.UNHEALTHY); // before the first poll
            assertThat(pollUntil(w, State.HEALTHY)).isEqualTo(State.HEALTHY);
            clock.advance(Duration.ofSeconds(11)); // staleAfter = 10 s: the watcher thread died or hangs
            assertThat(w.current().state()).isEqualTo(State.UNHEALTHY);
            assertThat(w.current().reason()).contains("stale");
        }
    }
}
