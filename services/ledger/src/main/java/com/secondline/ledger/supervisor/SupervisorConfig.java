package com.secondline.ledger.supervisor;

import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.time.Duration;
import org.slf4j.LoggerFactory;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;

/**
 * OM-30 (ADR-014 Addendum D). With {@code ledger.outbox.kafka-bootstrap} set, the ledger watches the supervisor's
 * consumer group in the background; unset, no event reaches any supervisor, so the reading is NOT_CONFIGURED (monitor/full
 * runs commit and are flagged {@code supervisor_gap}).
 */
@Configuration
@EnableScheduling
public class SupervisorConfig {
    static final String BOOTSTRAP = "ledger.outbox.kafka-bootstrap";

    @Bean
    SupervisorHealth supervisorHealth(Environment env, MeterRegistry meters) {
        String bootstrap = env.getProperty(BOOTSTRAP);
        if (bootstrap == null || bootstrap.isBlank()) {
            LoggerFactory.getLogger(SupervisorConfig.class)
                    .warn("supervisor watch OFF ({} unset): monitor/full runs are flagged supervisor_gap", BOOTSTRAP);
            return SupervisorHealth.Reading::notConfigured;
        }
        long maxLag = env.getProperty("ledger.supervisor.max-lag", Long.class, 1000L);
        Duration staleAfter = Duration.ofMillis(env.getProperty("ledger.supervisor.stale-after-ms", Long.class, 15_000L));
        return new KafkaSupervisorWatch(bootstrap, KafkaSupervisorWatch.GROUP, com.secondline.ledger.outbox.KafkaOutboxPublisher.TOPIC, maxLag, staleAfter,
                Clock.systemUTC(), meters);
    }

    @Bean
    WatchSchedule supervisorWatchSchedule(SupervisorHealth health) {
        return new WatchSchedule(health);
    }

    static final class WatchSchedule {
        private final SupervisorHealth health;

        WatchSchedule(SupervisorHealth health) {
            this.health = health;
        }

        @Scheduled(fixedDelayString = "${ledger.supervisor.poll-ms:2000}")
        void tick() {
            if (health instanceof KafkaSupervisorWatch w) w.poll();
        }
    }
}
