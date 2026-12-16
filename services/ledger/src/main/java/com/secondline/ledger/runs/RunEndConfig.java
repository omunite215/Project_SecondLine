package com.secondline.ledger.runs;

import com.secondline.ledger.supervisor.SupervisorDrain;
import com.secondline.ledger.supervisor.SupervisorI9;
import java.time.Duration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.jdbc.core.simple.JdbcClient;

/** Review #126 item 2: the end-of-run drain check. The timeout is a placeholder until dev-split measurements (KG-16). */
@Configuration
class RunEndConfig {
    @Bean
    RunEndCheck runEndCheck(JdbcClient jdbc, RunState runs, SupervisorDrain drain, SupervisorI9 i9, Environment env) {
        return new RunEndCheck(jdbc, runs, drain,
                Duration.ofMillis(env.getProperty("ledger.supervisor.drain-timeout-ms", Long.class, 30_000L)), i9);
    }
}
