package com.secondline.gateway.guard;

import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.token.RunClaims;
import java.util.UUID;
import java.util.function.IntSupplier;

/**
 * G10 harness safety (OM-12, ADR-014 Addendum B). Budgets (calls, wall time, cost units, C_msg) apply in every
 * condition; a supervisor/operator halt only in monitor/full; a BUDGET_EXCEEDED halt in every condition. The ledger's
 * agent_runs is authoritative; the store (Redis) only mirrors it. A halt stops future calls; it never undoes commits.
 */
public interface RunGuard {
    /** Count one verified call. RUN_HALTED once over budget (and durably halted); RETRYABLE_UNAVAILABLE if uncountable. */
    void admit(RunClaims run, ToolRoute route);

    /** True when the run has a halt that applies in its condition. */
    boolean halted(RunClaims run);

    /** Durable halt first (ledger), then the mirror. Idempotent; the first reason is kept. */
    DurableRuns.State halt(UUID ns, UUID run, String reason, String invariant);

    /** Spend one simulated counterparty message; the run's cap is looked up once with {@code budget}. */
    boolean tryConsumeMessage(RunClaims run, IntSupplier budget);

    /** One policy-evaluated write per run at a time, across gateway instances. */
    Lock policyLock(UUID run);

    interface Lock extends AutoCloseable {
        @Override
        void close();
    }
}
