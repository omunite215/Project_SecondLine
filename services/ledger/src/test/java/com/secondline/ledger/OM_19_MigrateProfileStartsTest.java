package com.secondline.ledger;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.WebApplicationType;
import org.springframework.context.ConfigurableApplicationContext;

/**
 * Found by OM-19 (bringing the stack up): the one-shot ledger-migrate service (ADR-019, profile migrate, no web
 * server) must start, run Flyway and exit. Web-only beans (security, receipts signing, review realm) are not loaded
 * there, so no controller may depend on them in that profile. Same arguments as compose, minus the secrets it
 * does not need.
 */
class OM_19_MigrateProfileStartsTest {
    @Test
    void OM_19_migrateProfileStartsWithoutWebOnlyBeans() {
        LedgerDb.migrate(); // the shared container; Flyway in the migrate profile is then a no-op validate + migrate
        SpringApplication app = new SpringApplication(LedgerApplication.class);
        app.setWebApplicationType(WebApplicationType.NONE);
        app.setAdditionalProfiles("migrate");
        try (ConfigurableApplicationContext ctx = app.run(
                "--spring.datasource.url=" + LedgerDb.jdbcUrl(),
                "--spring.datasource.username=ledger_migrator_svc",
                "--spring.datasource.password=" + LedgerDb.MIGRATOR_PW)) {
            assertThat(ctx.isActive()).isTrue();
        }
    }
}
