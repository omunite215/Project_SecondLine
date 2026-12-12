package com.secondline.ledger.observe;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.simple.JdbcClient;

/** OM-17: span allowlist on every exporter bean (OTLP included) and the review gauges. */
@Configuration(proxyBeanMethods = false)
public class ObservabilityConfig {
    @Bean
    static SpanExporterAllowlist spanExporterAllowlist() {
        return new SpanExporterAllowlist();
    }

    @Bean
    LedgerMetrics ledgerMetrics(JdbcClient jdbc, MeterRegistry meters) {
        return new LedgerMetrics(jdbc, meters);
    }
}
