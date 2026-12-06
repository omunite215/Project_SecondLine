package com.secondline.ledger.actions;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** OM-09 idempotency (built) and the OM-11 approval hook (until that card replaces the bean). */
@Configuration
public class ActionsConfig {
    @Bean
    IdempotencyGuard idempotencyGuard(org.springframework.jdbc.core.simple.JdbcClient jdbc) {
        return new JdbcIdempotencyGuard(jdbc); // OM-09
    }

    @Bean
    ApprovalCheck approvalCheck() {
        return ApprovalCheck.NONE_YET;
    }
}
