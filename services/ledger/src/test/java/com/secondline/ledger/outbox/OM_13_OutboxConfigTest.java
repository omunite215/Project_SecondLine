package com.secondline.ledger.outbox;

import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.ledger.LedgerDb;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** OM-13: the relay exists only with a bootstrap; without one, committed events wait in the outbox. */
class OM_13_OutboxConfigTest {
    final ApplicationContextRunner ctx = new ApplicationContextRunner()
            .withBean(JdbcClient.class, () -> JdbcClient.create(LedgerDb.app()))
            .withBean(TransactionTemplate.class, () -> new TransactionTemplate(new DataSourceTransactionManager(LedgerDb.app())))
            .withBean(MeterRegistry.class, SimpleMeterRegistry::new)
            .withUserConfiguration(OutboxConfig.class);

    @Test
    void OM_13_noBootstrapNoRelayButTheBacklogStillShows() {
        ctx.run(c -> {
            assertThat(c).doesNotHaveBean(OutboxRelay.class).hasSingleBean(OutboxMetrics.class);
            assertThat(c.getBean(MeterRegistry.class).find("ledger.outbox.backlog").gauge()).isNotNull();
        });
        ctx.withPropertyValues("ledger.outbox.kafka-bootstrap=  ").run(c -> assertThat(c).doesNotHaveBean(OutboxRelay.class));
        // no SpEL over the raw value: a quote reaches Kafka's own config check, which refuses it at startup (fail fast)
        ctx.withPropertyValues("ledger.outbox.kafka-bootstrap=it's").run(c -> assertThat(c).getFailure()
                .hasRootCauseInstanceOf(org.apache.kafka.common.config.ConfigException.class));
    }

    @Test
    void OM_13_bootstrapStartsTheRelay() {
        ctx.withPropertyValues("ledger.outbox.kafka-bootstrap=127.0.0.1:1", "ledger.outbox.poll-ms=600000")
                .run(c -> assertThat(c).hasSingleBean(OutboxRelay.class).hasSingleBean(KafkaOutboxPublisher.class));
    }
}
