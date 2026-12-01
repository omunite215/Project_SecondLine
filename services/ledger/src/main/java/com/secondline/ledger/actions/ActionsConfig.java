package com.secondline.ledger.actions;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** The OM-09 / OM-11 hooks until those cards replace these beans. */
@Configuration
public class ActionsConfig {
    @Bean
    IdempotencyGuard idempotencyGuard() {
        return IdempotencyGuard.PASS_THROUGH;
    }

    @Bean
    ApprovalCheck approvalCheck() {
        return ApprovalCheck.NONE_YET;
    }
}
