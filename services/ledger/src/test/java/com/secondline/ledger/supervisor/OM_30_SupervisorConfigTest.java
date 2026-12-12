package com.secondline.ledger.supervisor;

import static org.assertj.core.api.Assertions.assertThat;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.scheduling.config.ScheduledTaskHolder;

/**
 * OM-30: without a Kafka bootstrap the reading is NOT_CONFIGURED, with no watcher and no scheduler. A scheduler
 * thread would keep the one-shot {@code ledger-migrate} JVM from exiting (CI stack job, #126). With a bootstrap, the
 * watcher and its poll schedule exist.
 */
class OM_30_SupervisorConfigTest {
    final ApplicationContextRunner ctx = new ApplicationContextRunner()
            .withBean(MeterRegistry.class, SimpleMeterRegistry::new)
            .withUserConfiguration(SupervisorConfig.class);

    @Test
    void OM_30_noBootstrapIsNotConfiguredAndSchedulesNothing() {
        ctx.run(c -> {
            assertThat(c).hasSingleBean(SupervisorHealth.class).doesNotHaveBean(KafkaSupervisorWatch.class)
                    .doesNotHaveBean(ScheduledTaskHolder.class);
            assertThat(c.getBean(SupervisorHealth.class).current().state()).isEqualTo(SupervisorHealth.State.NOT_CONFIGURED);
        });
        ctx.withPropertyValues("ledger.outbox.kafka-bootstrap=  ")
                .run(c -> assertThat(c).doesNotHaveBean(KafkaSupervisorWatch.class).doesNotHaveBean(ScheduledTaskHolder.class));
    }

    @Test
    void OM_30_bootstrapStartsTheWatchAndItsSchedule() {
        ctx.withPropertyValues("ledger.outbox.kafka-bootstrap=127.0.0.1:1", "ledger.supervisor.poll-ms=600000").run(c -> {
            assertThat(c).hasSingleBean(KafkaSupervisorWatch.class).hasSingleBean(ScheduledTaskHolder.class);
            assertThat(c.getBean(SupervisorHealth.class).current().state()).isEqualTo(SupervisorHealth.State.UNHEALTHY);
        });
    }
}
