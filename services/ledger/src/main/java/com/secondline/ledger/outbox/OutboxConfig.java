package com.secondline.ledger.outbox;

import io.micrometer.core.instrument.MeterRegistry;
import java.time.Duration;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Condition;
import org.springframework.context.annotation.ConditionContext;
import org.springframework.context.annotation.Conditional;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.core.type.AnnotatedTypeMetadata;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * OM-13. The metrics always exist. The relay runs only when {@code ledger.outbox.kafka-bootstrap} is set; unset,
 * committed events wait in the outbox (nothing lost, financial state unaffected), the backlog metric grows and startup
 * logs that the relay is off.
 */
@Configuration
public class OutboxConfig {
    static final String BOOTSTRAP = "ledger.outbox.kafka-bootstrap";

    @Bean
    OutboxMetrics outboxMetrics(JdbcClient jdbc, MeterRegistry meters, Environment env) {
        if (!BootstrapSet.isSet(env)) {
            LoggerFactory.getLogger(OutboxConfig.class).info("outbox relay OFF ({} unset): events wait in ledger.outbox_events", BOOTSTRAP);
        }
        return new OutboxMetrics(jdbc, meters);
    }

    /** Non-blank bootstrap (a plain property check: no SpEL over the raw value). */
    static final class BootstrapSet implements Condition {
        static boolean isSet(Environment env) {
            String v = env.getProperty(BOOTSTRAP);
            return v != null && !v.isBlank();
        }

        @Override
        public boolean matches(ConditionContext context, AnnotatedTypeMetadata metadata) {
            return isSet(context.getEnvironment());
        }
    }

    @Configuration
    @EnableScheduling
    @Conditional(BootstrapSet.class)
    static class Relay {
        @Bean(destroyMethod = "close")
        KafkaOutboxPublisher outboxPublisher(Environment env) {
            return new KafkaOutboxPublisher(env.getRequiredProperty(BOOTSTRAP), Duration.ofSeconds(10));
        }

        @Bean
        OutboxRelay outboxRelay(JdbcClient jdbc, TransactionTemplate tx, KafkaOutboxPublisher publisher, OutboxMetrics metrics) {
            return new OutboxRelay(jdbc, tx, publisher, 100, Duration.ofSeconds(30), Duration.ofSeconds(20), metrics);
        }

        @Bean
        RelaySchedule relaySchedule(OutboxRelay relay) {
            return new RelaySchedule(relay);
        }
    }

    static final class RelaySchedule {
        private final OutboxRelay relay;

        RelaySchedule(OutboxRelay relay) {
            this.relay = relay;
        }

        @Scheduled(fixedDelayString = "${ledger.outbox.poll-ms:200}")
        void tick() {
            relay.tick();
        }
    }
}
