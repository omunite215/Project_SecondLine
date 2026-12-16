package com.secondline.ledger.runs;

import com.secondline.ledger.supervisor.SupervisorDrain;
import com.secondline.ledger.supervisor.SupervisorI9;
import java.time.Duration;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-30 review #126 item 2 (ADR-014 Addendum D): the end-of-run drain check. The runner (KG-15) calls it when a run
 * ends (completed, halted or out of budget). A monitor/full run gets supervisor_gap when its events were not all
 * published by the outbox relay, or the supervisor group did not commit past them, within the drain timeout: the
 * detective layer did not see the whole run, even if the group looked healthy (a wedged member, or a dead one still
 * inside its session timeout). Off has no detective layer. A run that emitted no events has nothing to drain.
 */
public class RunEndCheck {
    private static final long POLL_MS = 200;
    private final JdbcClient jdbc;
    private final RunState runs;
    private final SupervisorDrain drain;
    private final Duration timeout;
    private final SupervisorI9 i9;

    public RunEndCheck(JdbcClient jdbc, RunState runs, SupervisorDrain drain, Duration timeout, SupervisorI9 i9) {
        this.i9 = i9;
        this.jdbc = jdbc;
        this.runs = runs;
        this.drain = drain;
        this.timeout = timeout;
    }

    public RunState.Status check(UUID ns, UUID run) {
        runs.status(ns, run); // PERMISSION_DENIED unless the ns is loaded and the run registered in it
        String controls = jdbc.sql("SELECT controls FROM ledger.agent_runs WHERE ns = ? AND run_id = ?").params(ns, run)
                .query(String.class).single();
        if ("off".equals(controls)) return runs.status(ns, run); // no detective layer: supervisor_i9 absent (n/a)
        if (events(ns, "") > 0 && !drained(ns)) runs.markSupervisorGap(ns, run);
        // OM-35 (Addendum A): a supervisor that died after the last commit still flags the run here
        if (!i9.live()) runs.markI9Unobserved(ns, run);
        RunState.Status s = runs.status(ns, run);
        return s.withSupervisorI9(s.i9Unobserved() ? "not_evaluated" : "live");
    }

    private boolean drained(UUID ns) {
        long deadline = System.nanoTime() + timeout.toNanos();
        while (events(ns, " AND published_at IS NULL") > 0) {
            if (System.nanoTime() - deadline >= 0) return false; // never reached Kafka: no supervisor saw them
            try {
                Thread.sleep(POLL_MS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        long left = Math.max(0, deadline - System.nanoTime());
        return drain.drainedWithin(Duration.ofNanos(left));
    }

    /** One run per namespace (KG-15), so the namespace's outbox is the run's events. */
    private long events(UUID ns, String where) {
        return jdbc.sql("SELECT count(*) FROM ledger.outbox_events WHERE ns = ?" + where).params(ns).query(Long.class).single();
    }
}
