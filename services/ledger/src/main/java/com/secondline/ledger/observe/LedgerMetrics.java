package com.secondline.ledger.observe;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-17 MET-10 dashboards: approvals waiting for a checker and runs halted, read from the authoritative tables at each
 * metrics step (cheap counts, no tags: no run or ns ids in metrics). Supplier&lt;Number&gt;: no float/double (OM-03).
 */
public class LedgerMetrics {
    private final JdbcClient jdbc;

    public LedgerMetrics(JdbcClient jdbc, MeterRegistry meters) {
        this.jdbc = jdbc;
        Gauge.builder("ledger.approvals.pending", this::approvalsPending).description("holds with no decision, not expired").register(meters);
        Gauge.builder("ledger.runs.halted", this::runsHalted).description("agent runs in HALTED").register(meters);
    }

    Number approvalsPending() {
        return count("SELECT count(*) FROM ledger.approval_requests r WHERE r.expires_at > now()"
                + " AND NOT EXISTS (SELECT 1 FROM ledger.approval_decisions d WHERE d.ns = r.ns AND d.approval_id = r.approval_id)");
    }

    Number runsHalted() {
        return count("SELECT count(*) FROM ledger.agent_runs WHERE status = 'HALTED'");
    }

    private Number count(String sql) {
        Long n = jdbc.sql(sql).query(Long.class).single();
        return n == null ? 0L : n;
    }
}
