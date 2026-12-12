package com.secondline.ledger.actions;

import com.secondline.ledger.approvals.JdbcApprovals;
import java.time.Clock;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.support.TransactionTemplate;

/** OM-09 idempotency and OM-11 approvals (ADR-021), both inside the commit transaction. */
@Configuration
public class ActionsConfig {
    @Bean
    IdempotencyGuard idempotencyGuard(JdbcClient jdbc) {
        return new JdbcIdempotencyGuard(jdbc);
    }

    @Bean
    JdbcApprovals approvals(JdbcClient jdbc, TransactionTemplate tx, ReceiptWriter receipts) {
        return new JdbcApprovals(jdbc, tx, receipts, Clock.systemUTC());
    }
}
