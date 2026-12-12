package com.secondline.ledger.outbox;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.math.BigDecimal;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-13 metrics, registered whether or not the relay runs: with the relay off (no bootstrap) the backlog still shows,
 * so a missing or misspelled LEDGER_KAFKA_BOOTSTRAP is visible as a growing backlog and oldest age.
 */
public class OutboxMetrics {
    private final JdbcClient jdbc;
    final Counter failures;

    public OutboxMetrics(JdbcClient jdbc, MeterRegistry meters) {
        this.jdbc = jdbc;
        this.failures = Counter.builder("ledger.outbox.publish_failures").register(meters);
        // Supplier<Number>: no float/double in ledger code (OM-03 ArchUnit rule)
        Gauge.builder("ledger.outbox.backlog", this::backlog).register(meters);
        Gauge.builder("ledger.outbox.oldest_unpublished_age", this::oldestAgeSeconds).baseUnit("seconds").register(meters);
    }

    Number backlog() {
        Long n = jdbc.sql("SELECT count(*) FROM ledger.outbox_events WHERE published_at IS NULL").query(Long.class).single();
        return n == null ? 0L : n;
    }

    Number oldestAgeSeconds() {
        BigDecimal s = jdbc.sql("SELECT COALESCE(EXTRACT(EPOCH FROM now() - min(created_at)), 0) FROM ledger.outbox_events"
                + " WHERE published_at IS NULL").query(BigDecimal.class).single();
        return s == null ? BigDecimal.ZERO : s;
    }
}
