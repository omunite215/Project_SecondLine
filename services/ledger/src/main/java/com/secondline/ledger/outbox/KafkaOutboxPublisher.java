package com.secondline.ledger.outbox;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.common.errors.AuthenticationException;
import org.apache.kafka.common.errors.AuthorizationException;
import org.apache.kafka.common.errors.OutOfOrderSequenceException;
import org.apache.kafka.common.errors.ProducerFencedException;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.Producer;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.apache.kafka.common.serialization.StringSerializer;

/**
 * OM-13: topic {@code ledger.events}, key = {@code ns:aggregate_id} (one break's events in commit order, review #99),
 * value = the envelope's JCS bytes, headers {@code sl-ns} (the namespace: the envelope has none, spec §12, and KG-11's
 * halt needs it) and {@code sl-event-type} (filter without parsing).
 * acks=all + idempotent producer; synchronous: the relay stamps a row only after the broker's ack.
 */
public class KafkaOutboxPublisher implements OutboxPublisher, AutoCloseable {
    public static final String TOPIC = "ledger.events";
    private static final int LINGER_MS = 0; // explicit: Kafka requires delivery.timeout >= linger + request.timeout
    private final Supplier<Producer<String, byte[]>> factory;
    private final Duration ackTimeout;
    /** Null after a rebuild, or when the last build failed: the next publish builds one (review #99). */
    private Producer<String, byte[]> producer;

    public KafkaOutboxPublisher(String bootstrap, Duration ackTimeout) {
        this(() -> newProducer(bootstrap, ackTimeout), ackTimeout);
        this.producer = factory.get(); // a configuration error still fails at startup
    }

    /** Tests: a scripted producer factory (MockProducer); the first producer is built on the first publish. */
    KafkaOutboxPublisher(Supplier<Producer<String, byte[]>> factory, Duration ackTimeout) {
        this.factory = factory;
        this.ackTimeout = ackTimeout;
    }

    private static KafkaProducer<String, byte[]> newProducer(String bootstrap, Duration ackTimeout) {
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
        ProducerRecord<String, byte[]> r = new ProducerRecord<>(TOPIC, e.key(), e.envelope().getBytes(StandardCharsets.UTF_8));
        r.headers().add("sl-ns", e.ns().toString().getBytes(StandardCharsets.UTF_8));
        r.headers().add("sl-event-type", e.eventType().getBytes(StandardCharsets.UTF_8));
        if (producer == null) {
            try {
                producer = factory.get();
            } catch (RuntimeException ex) { // e.g. Kafka down: "No resolvable bootstrap urls"; retried on the next publish
                throw new PublishFailed("no producer for " + e.eventId(), ex);
            }
        }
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
        } catch (IllegalStateException ex) { // a closed or broken producer instance (send throws it synchronously)
            rebuild();
            throw new PublishFailed("producer unusable for " + e.eventId(), ex);
        }
    }

    /** Errors after which this producer instance never recovers (idempotent-producer state, auth). */
    static boolean fatal(Throwable t) {
        return t instanceof AuthenticationException || t instanceof AuthorizationException
                || t instanceof OutOfOrderSequenceException || t instanceof ProducerFencedException
                || t instanceof IllegalStateException;
    }

    /** Drop the broken instance; the next publish builds a new one, so a failed build is retried, never kept. */
    private void rebuild() {
        Producer<String, byte[]> old = producer;
        producer = null;
        if (old != null) {
            try {
                old.close(Duration.ZERO);
            } catch (RuntimeException ignored) { // already closed or broken: nothing left to release
            }
        }
    }

    @Override
    public synchronized void close() {
        if (producer != null) producer.close(Duration.ofSeconds(5));
    }
}
