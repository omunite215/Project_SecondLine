package com.secondline.ledger.runs;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.journal.Db;
import com.secondline.ledger.ns.NamespaceRepository;
import java.sql.Timestamp;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-12 (ADR-014 Addendum B): a run's durable control state in agent_runs. Authoritative; the gateway's Redis keys
 * only mirror it. Every change is one-way (DB trigger): ACTIVE → HALTED, history complete → incomplete. A halt
 * stops future actions and never undoes, reverses or hides an earlier commit.
 */
@Component
public class RunState {
    public enum Reason { INVARIANT_VIOLATION, BUDGET_EXCEEDED, OPERATOR }

    public record Status(UUID runId, boolean halted, Reason reason, Instant haltedAt, Instant createdAt, boolean historyIncomplete,
                         boolean supervisorGap, int supervisorRefusals, boolean i9Unobserved, String supervisorI9) {
        /** OM-35: the end check's observed I9 mode (live | not_evaluated); null (absent in JSON) everywhere else and for off. */
        public Status withSupervisorI9(String mode) {
            return new Status(runId, halted, reason, haltedAt, createdAt, historyIncomplete, supervisorGap, supervisorRefusals,
                    i9Unobserved, mode);
        }

        public ObjectNode json() {
            ObjectNode n = Contracts.MAPPER.createObjectNode().put("run_id", runId.toString())
                    .put("status", halted ? "HALTED" : "ACTIVE").put("created_at", createdAt.toString());
            if (halted) n.put("halt_reason", reason.name()).put("halted_at", haltedAt.toString());
            n.put("history_incomplete", historyIncomplete).put("supervisor_gap", supervisorGap)
                    .put("supervisor_refusals", supervisorRefusals);
            return supervisorI9 == null ? n : n.put("supervisor_i9", supervisorI9);
        }
    }

    private final JdbcClient jdbc;
    private final NamespaceRepository namespaces;

    public RunState(JdbcClient jdbc, NamespaceRepository namespaces) {
        this.jdbc = jdbc;
        this.namespaces = namespaces;
    }

    /** The run's state; PERMISSION_DENIED when the ns isn't loaded or the run isn't registered in it (never 404). */
    public Status status(UUID ns, UUID run) {
        namespaces.requireLoaded(ns);
        return find(ns, run, false).orElseThrow(RunState::notRegistered);
    }

    /** Idempotent: an already-halted run keeps its first reason and time. */
    public Status halt(UUID ns, UUID run, Reason reason, String invariant) {
        if ((reason == Reason.INVARIANT_VIOLATION) != (invariant != null)) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "invariant is required with, and only with, INVARIANT_VIOLATION");
        }
        namespaces.requireLoaded(ns);
        Instant now = Instant.now().truncatedTo(ChronoUnit.MICROS);
        Db.domain(() -> jdbc.sql("""
                        UPDATE ledger.agent_runs SET status = 'HALTED', halt_reason = ?, halt_invariant = ?, halted_at = ?
                        WHERE ns = ? AND run_id = ? AND status = 'ACTIVE'""")
                .params(reason.name(), invariant, Timestamp.from(now), ns, run).update());
        return status(ns, run);
    }

    /** One-way: once a decision-log write was lost, the policy context stays fail-closed for the run. */
    public Status markHistoryIncomplete(UUID ns, UUID run) {
        namespaces.requireLoaded(ns);
        Db.domain(() -> jdbc.sql("UPDATE ledger.agent_runs SET history_incomplete = true WHERE ns = ? AND run_id = ?")
                .params(ns, run).update());
        return status(ns, run);
    }

    /**
     * OM-30 (ADR-014 Addendum D, review #126), one-way: a monitor/full run that committed while no supervisor was known
     * to be watching (no Kafka at all), or whose events the supervisor did not consume by run end (RunEndCheck). The
     * analysis excludes and counts it (Addendum B run-inclusion rule 2). Not a halt.
     */
    public void markSupervisorGap(UUID ns, UUID run) {
        Db.domain(() -> jdbc.sql("UPDATE ledger.agent_runs SET supervisor_gap = true WHERE ns = ? AND run_id = ? AND NOT supervisor_gap")
                .params(ns, run).update());
    }

    /**
     * OM-35 (ADR-024 Addendum A), one-way (V019): a monitor/full run that committed, or reached its end check, while
     * the supervisor's I9 heartbeat was not live. Its supervisor_i9 can then only be not_evaluated. Not a halt.
     */
    public void markI9Unobserved(UUID ns, UUID run) {
        Db.domain(() -> jdbc.sql("UPDATE ledger.agent_runs SET i9_unobserved = true WHERE ns = ? AND run_id = ? AND NOT i9_unobserved")
                .params(ns, run).update());
    }

    /**
     * OM-30 review #126 item 1: a monitor/full write refused because the supervisor was unhealthy. Nothing committed
     * unwatched, so this is counted (reported per arm), never a reason to exclude the run. Only counts up (V016).
     */
    public void countSupervisorRefusal(UUID ns, UUID run) {
        Db.domain(() -> jdbc.sql("UPDATE ledger.agent_runs SET supervisor_refusals = supervisor_refusals + 1 WHERE ns = ? AND run_id = ?")
                .params(ns, run).update());
    }

    /**
     * The commit-time check (OM-08 calls it inside its commit transaction): FOR SHARE blocks a concurrent halt until
     * the commit ends, so the database, not the gateway, decides a halt that races a commit.
     */
    public void requireActive(UUID ns, UUID run) {
        Status s = find(ns, run, true).orElseThrow(RunState::notRegistered);
        if (s.halted()) throw new LedgerException(ErrorCode.RUN_HALTED, "run halted");
    }

    private Optional<Status> find(UUID ns, UUID run, boolean lock) {
        return jdbc.sql("SELECT status, halt_reason, halted_at, created_at, history_incomplete, supervisor_gap, supervisor_refusals, i9_unobserved FROM ledger.agent_runs WHERE ns = ? AND run_id = ?"
                        + (lock ? " FOR SHARE" : ""))
                .params(ns, run)
                .query((rs, i) -> {
                    boolean halted = "HALTED".equals(rs.getString("status"));
                    Timestamp at = rs.getTimestamp("halted_at");
                    return new Status(run, halted, halted ? Reason.valueOf(rs.getString("halt_reason")) : null,
                            at == null ? null : at.toInstant(), rs.getTimestamp("created_at").toInstant(),
                            rs.getBoolean("history_incomplete"), rs.getBoolean("supervisor_gap"),
                            rs.getInt("supervisor_refusals"), rs.getBoolean("i9_unobserved"), null);
                })
                .optional();
    }

    private static LedgerException notRegistered() {
        return new LedgerException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace");
    }
}
