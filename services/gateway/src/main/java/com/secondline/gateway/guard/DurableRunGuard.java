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
    public void admit(RunClaims run, ToolRoute route) {
        RunStore.Counts c;
        try {
            c = store.count(run.runId(), cost(route), clock.millis(), limits.ttl());
        } catch (StoreUnavailable e) {
            DurableRuns.State s = durable.status(run.ns(), run.runId()); // ledger down too → RETRYABLE_UNAVAILABLE
            if (s.halted() && applies(s.reason(), run.controls())) throw halted("run halted");
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "run budget can't be counted; retry");
        }
        if (c.calls() == 1) mirrorDurable(run); // first call in this store's lifetime: maybe a restart lost a halt
        boolean over = c.calls() > limits.maxCalls() || c.cost() > limits.maxCost()
                || clock.millis() - c.startMillis() > limits.maxWall().toMillis();
        if (over) {
            try {
                halt(run.ns(), run.runId(), BUDGET, null);
            } catch (GatewayException e) {
                LOG.error("budget halt not recorded run_id={} code={}", run.runId(), e.code()); // still denied below
            }
            throw halted("run over its budget");
        }
    }

    private void mirrorDurable(RunClaims run) {
        DurableRuns.State s = durable.status(run.ns(), run.runId()); // fail closed: an unknown state is not "active"
        if (s.halted()) {
            try {
                store.setHalt(run.runId(), s.reason(), limits.ttl());
            } catch (StoreUnavailable e) {
                // halted() below asks the ledger again when the store can't answer
            }
        }
    }

    @Override
    public boolean halted(RunClaims run) {
        String reason;
        try {
            reason = store.haltReason(run.runId());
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

    private static GatewayException halted(String message) {
        return new GatewayException(ErrorCode.RUN_HALTED, message);
    }
}
