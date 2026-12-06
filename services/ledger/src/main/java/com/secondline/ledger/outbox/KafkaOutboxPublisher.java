package com.secondline.ledger.outbox;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.common.errors.AuthenticationException;
import org.apache.kafka.common.errors.AuthorizationException;
import org.apache.kafka.common.errors.OutOfOrderSequenceException;
import org.apache.kafka.common.errors.ProducerFencedException;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.apache.kafka.common.serialization.StringSerializer;

/**
 * OM-13: topic {@code ledger.events}, key = run_id (per-run order, §12), value = the envelope's JCS bytes, headers
 * {@code sl-ns} (the namespace; the envelope has none and KG-11's halt needs it) and {@code sl-event-type}.
 * acks=all + idempotent producer; synchronous: the relay stamps a row only after the broker's ack.
 */
public class KafkaOutboxPublisher implements OutboxPublisher, AutoCloseable {
    public static final String TOPIC = "ledger.events";
    private static final int LINGER_MS = 0; // explicit: Kafka requires delivery.timeout >= linger + request.timeout
    private final String bootstrap;
    private final Duration ackTimeout;
    private KafkaProducer<String, byte[]> producer;

    public KafkaOutboxPublisher(String bootstrap, Duration ackTimeout) {
        this.bootstrap = bootstrap;
        this.ackTimeout = ackTimeout;
        this.producer = newProducer();
    }

    private KafkaProducer<String, byte[]> newProducer() {
        int request = (int) Math.min(ackTimeout.toMillis(), 30_000);
        return new KafkaProducer<>(Map.of(
                ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrap,
                ProducerConfig.ACKS_CONFIG, "all",
                ProducerConfig.ENABLE_IDEMPOTENCE_CONFIG, true,
                ProducerConfig.CLIENT_ID_CONFIG, "ledger-outbox-relay",
                ProducerConfig.LINGER_MS_CONFIG, LINGER_MS,
                ProducerConfig.REQUEST_TIMEOUT_MS_CONFIG, request,
                ProducerConfig.DELIVERY_TIMEOUT_MS_CONFIG, request + LINGER_MS,
                ProducerConfig.MAX_BLOCK_MS_CONFIG, ackTimeout.toMillis()),
                new StringSerializer(), new ByteArraySerializer());
    }

    @Override
    public synchronized void publish(OutboxRecord e) throws PublishFailed {
        ProducerRecord<String, byte[]> r = new ProducerRecord<>(TOPIC, e.runId(), e.envelope().getBytes(StandardCharsets.UTF_8));
        r.headers().add("sl-ns", e.ns().toString().getBytes(StandardCharsets.UTF_8));
        r.headers().add("sl-event-type", e.eventType().getBytes(StandardCharsets.UTF_8));
        try {
            producer.send(r).get(ackTimeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (ExecutionException ex) {
            Throwable cause = ex.getCause() == null ? ex : ex.getCause();
            if (fatal(cause)) rebuild();
            throw new PublishFailed("broker did not acknowledge " + e.eventId(), cause);
        } catch (TimeoutException ex) {
            throw new PublishFailed("broker did not acknowledge " + e.eventId() + " in time", ex);
        } catch (org.apache.kafka.common.KafkaException ex) {
            if (fatal(ex)) rebuild();
            throw new PublishFailed("send refused for " + e.eventId(), ex);
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new PublishFailed("interrupted", ex);
        }
    }

    /** Errors after which this producer instance never recovers (idempotent-producer state, auth). */
    static boolean fatal(Throwable t) {
        return t instanceof AuthenticationException || t instanceof AuthorizationException
                || t instanceof OutOfOrderSequenceException || t instanceof ProducerFencedException
                || t instanceof IllegalStateException;
    }

    private void rebuild() {
        try {
            producer.close(Duration.ZERO);
        } finally {
            producer = newProducer();
        }
    }

    @Override
    public synchronized void close() {
        producer.close(Duration.ofSeconds(5));
    }
}
