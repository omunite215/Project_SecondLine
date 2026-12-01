package com.secondline.gateway.guard;

import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.route.RouteKind;
import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.token.RunClaims;
import java.time.Clock;
import java.time.Duration;
import java.util.UUID;
import java.util.function.IntSupplier;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** {@link RunGuard} on a fast mirror ({@link RunStore}) over the ledger's authoritative state ({@link DurableRuns}). */
public class DurableRunGuard implements RunGuard {
    private static final Logger LOG = LoggerFactory.getLogger(DurableRunGuard.class);
    static final String BUDGET = "BUDGET_EXCEEDED";
    /** Longer than the slowest serialized write (OPA 200 ms + ledger 5 s timeouts + log); no renewal (documented). */
    static final Duration LOCK_LEASE = Duration.ofSeconds(30);
    static final Duration LOCK_WAIT = Duration.ofSeconds(2);

    private final RunStore store;
    private final DurableRuns durable;
    private final RunLimits limits;
    private final Clock clock;

    public DurableRunGuard(RunStore store, DurableRuns durable, RunLimits limits, Clock clock) {
        this.store = store;
        this.durable = durable;
        this.limits = limits;
        this.clock = clock;
    }

    /** ADR-014: budget halts apply in every condition; supervisor/operator halts only in monitor and full. */
    static boolean applies(String reason, String controls) {
        return reason != null && (BUDGET.equals(reason) || !"off".equals(controls));
    }

    /** PLANNED cost units until SH-10: a write costs more than a read or a simulated message. */
    static int cost(ToolRoute route) {
        return route.kind() == RouteKind.SIMULATED || "read".equals(route.risk()) ? 1 : 5;
    }

    @Override
    public Admission admit(RunClaims run, ToolRoute route) {
        RunStore.Counts c;
        try {
            c = store.count(run.runId(), cost(route), clock.millis(), limits.ttl());
        } catch (StoreUnavailable e) {
            DurableRuns.State s = durable.status(run.ns(), run.runId()); // ledger down too → RETRYABLE_UNAVAILABLE
            if (s.halted() && applies(s.reason(), run.controls())) throw halted();
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "temporarily unavailable; retry");
        }
        long start = c.startMillis();
        String reason = c.haltReason();
        if (!c.mirrored()) { // cold store (new run, or a restart lost the mirror): the ledger decides first
            DurableRuns.State s = mirrorDurable(run, start);
            start = Math.min(start, s.createdAt().toEpochMilli());
            reason = s.halted() ? s.reason() : null;
        }
        boolean over = c.calls() > limits.maxCalls() || c.cost() > limits.maxCost()
                || clock.millis() - start > limits.maxWall().toMillis();
        if (over) {
            try {
                halt(run.ns(), run.runId(), BUDGET, null);
            } catch (GatewayException e) {
                LOG.error("budget halt not recorded run_id={} code={}", run.runId(), e.code()); // still denied below
            }
            LOG.info("run over its budget run_id={}", run.runId()); // the agent only sees "run halted"
            throw halted();
        }
        return new Admission(reason);
    }

    /**
     * Load the ledger's state into the store (security review: a failed read leaves the marker unset, so the next
     * call asks again; halt + marker + start are written in one atomic step).
     */
    private DurableRuns.State mirrorDurable(RunClaims run, long storeStart) {
        DurableRuns.State s = durable.status(run.ns(), run.runId()); // fail closed: an unknown state is not "active"
        try {
            store.markMirrored(run.runId(), Math.min(storeStart, s.createdAt().toEpochMilli()), s.halted() ? s.reason() : null,
                    limits.ttl());
        } catch (StoreUnavailable e) {
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "temporarily unavailable; retry");
        }
        return s;
    }

    /** Marker-aware: without the mirror marker the store's "no halt" means nothing, so the ledger answers. */
    @Override
    public boolean halted(RunClaims run) {
        String reason;
        try {
            RunStore.HaltState h = store.haltState(run.runId());
            if (h.mirrored()) {
                reason = h.haltReason();
            } else {
                DurableRuns.State s = durable.status(run.ns(), run.runId());
                reason = s.halted() ? s.reason() : null;
            }
        } catch (StoreUnavailable e) {
            DurableRuns.State s = durable.status(run.ns(), run.runId());
            reason = s.halted() ? s.reason() : null;
        }
        return applies(reason, run.controls());
    }

    @Override
    public DurableRuns.State halt(UUID ns, UUID run, String reason, String invariant) {
        DurableRuns.State s = durable.halt(ns, run, reason, invariant); // authoritative first
        try {
            store.setHalt(run, s.reason(), limits.ttl());
        } catch (StoreUnavailable e) {
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "halt recorded; mirror failed, retry the halt");
        }
        return s;
    }

    @Override
    public boolean tryConsumeMessage(RunClaims run, IntSupplier budget) {
        try {
            Long cap = store.messageCap(run.runId());
            long limit = cap != null ? cap : store.messageCap(run.runId(), budget.getAsInt(), limits.ttl());
            return store.incrMessages(run.runId(), limits.ttl()) <= limit;
        } catch (StoreUnavailable e) {
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "message budget unavailable");
        }
    }

    @Override
    public Lock policyLock(UUID run) {
        long deadline = System.nanoTime() + LOCK_WAIT.toNanos(); // real time: a fixed test clock never advances
        try {
            while (true) {
                String token = store.tryLock(run, LOCK_LEASE);
                if (token != null) {
                    return () -> {
                        try {
                            store.unlock(run, token);
                        } catch (StoreUnavailable e) {
                            LOG.warn("policy lock release failed run_id={}; it expires with its lease", run);
                        }
                    };
                }
                if (System.nanoTime() - deadline >= 0) break;
                Thread.sleep(20);
            }
        } catch (StoreUnavailable e) {
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "run lock unavailable; retry");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "another policy-evaluated write of this run is in progress; retry");
    }

    /** One message for every halt: the agent can't tell a budget halt from a supervisor one (leakage review). */
    private static GatewayException halted() {
        return new GatewayException(ErrorCode.RUN_HALTED, "run halted");
    }
}
