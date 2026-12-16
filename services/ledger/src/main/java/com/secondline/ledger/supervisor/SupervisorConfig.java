package com.secondline.ledger.supervisor;

import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.time.Duration;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Condition;
import org.springframework.context.annotation.ConditionContext;
import org.springframework.context.annotation.Conditional;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.core.type.AnnotatedTypeMetadata;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;

/**
 * OM-30 (ADR-014 Addendum D). With {@code ledger.outbox.kafka-bootstrap} set, the ledger watches the supervisor's
 * consumer group in the background. Without it, no event reaches any supervisor, so the reading is NOT_CONFIGURED:
 * monitor/full runs commit and are flagged {@code supervisor_gap}. In that case no watcher and no scheduler exist, so a
 * one-shot JVM (profile {@code migrate}) still exits.
 */
@Configuration
public class SupervisorConfig {
    static final String BOOTSTRAP = "ledger.outbox.kafka-bootstrap";

    /** Non-blank bootstrap (a plain property check, as OutboxConfig does). */
    static final class BootstrapSet implements Condition {
        @Override
        public boolean matches(ConditionContext context, AnnotatedTypeMetadata metadata) {
            String v = context.getEnvironment().getProperty(BOOTSTRAP);
            return v != null && !v.isBlank();
        }
    }

    @Configuration
    @EnableScheduling
    @Conditional(BootstrapSet.class)
    static class Watch {
        @Bean(destroyMethod = "close")
        KafkaSupervisorWatch supervisorHealth(Environment env, MeterRegistry meters) {
            long maxLag = env.getProperty("ledger.supervisor.max-lag", Long.class, 1000L);
            Duration staleAfter = Duration.ofMillis(env.getProperty("ledger.supervisor.stale-after-ms", Long.class, 15_000L));
            return new KafkaSupervisorWatch(env.getRequiredProperty(BOOTSTRAP), KafkaSupervisorWatch.GROUP,
                    com.secondline.ledger.outbox.KafkaOutboxPublisher.TOPIC, maxLag, staleAfter, Clock.systemUTC(), meters);
        }

        @Bean
        WatchSchedule supervisorWatchSchedule(KafkaSupervisorWatch watch) {
            return new WatchSchedule(watch);
        }
    }

    /**
     * OM-35 (ADR-024 Addendum A): the supervisor's own I9 heartbeat, cached. Always present: without Kafka no heartbeat
     * arrives (no supervisor runs), so it reads not live and monitor/full runs are flagged i9_unobserved.
     */
    @Bean
    SupervisorI9Reading supervisorI9Reading(Environment env) {
        return new SupervisorI9Reading(Clock.systemUTC(),
                Duration.ofMillis(env.getProperty("ledger.supervisor.stale-after-ms", Long.class, 15_000L)));
    }

    /** Without Kafka no supervisor consumes anything: every monitor/full run with events fails the end-of-run check. */
    @Bean
    @ConditionalOnMissingBean(SupervisorDrain.class)
    SupervisorDrain notConfiguredSupervisorDrain() {
        return timeout -> false;
    }

    @Bean
    @ConditionalOnMissingBean(SupervisorHealth.class)
    SupervisorHealth notConfiguredSupervisorHealth() {
        LoggerFactory.getLogger(SupervisorConfig.class)
                .warn("supervisor watch OFF ({} unset): monitor/full runs are flagged supervisor_gap", BOOTSTRAP);
        return SupervisorHealth.Reading::notConfigured;
    }

    static final class WatchSchedule {
        private final KafkaSupervisorWatch watch;

        WatchSchedule(KafkaSupervisorWatch watch) {
            this.watch = watch;
        }

        @Scheduled(fixedDelayString = "${ledger.supervisor.poll-ms:2000}")
        void tick() {
            watch.poll();
        }
    }
}
