package com.secondline.gateway.guard;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.route.ToolRoutes;
import com.secondline.gateway.token.RunClaims;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

/**
 * OM-12 §11 §8 (REQ-008 T-SEC-07 SEC-13, ADR-014 Addendum B): budgets and halts survive the gateway, Redis is only
 * a mirror, and "Redis down ⇒ the durable check still blocks".
 */
class OM_12_DurableRunGuardTest {
    static final UUID NS = UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final Instant T0 = Instant.parse("2026-12-01T10:00:00Z");
    static final ToolRoute READ = ToolRoutes.of("get_break");
    static final ToolRoute WRITE = ToolRoutes.of("propose_adjustment");

    final MemoryRunStore store = new MemoryRunStore();
    final FakeDurableRuns durable = new FakeDurableRuns();
    final AtomicReference<Instant> now = new AtomicReference<>(T0);
    final Clock clock = new Clock() {
        public ZoneOffset getZone() { return ZoneOffset.UTC; }
        public Clock withZone(java.time.ZoneId z) { return this; }
        public Instant instant() { return now.get(); }
    };

    static RunClaims run(String controls) {
        return new RunClaims(UUID.randomUUID(), NS, "scn_00000042", "agt_00000001", controls, Set.of("get_break"), T0.plusSeconds(3600));
    }

    DurableRunGuard guard(int calls, Duration wall, long cost) {
        return new DurableRunGuard(store, durable, new RunLimits(calls, wall, cost, wall.plusHours(1)), clock);
    }

    static void halted(Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(GatewayException.class)
                .satisfies(e -> assertThat(((GatewayException) e).code()).isEqualTo(ErrorCode.RUN_HALTED));
    }

    static void unavailable(Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(GatewayException.class)
                .satisfies(e -> assertThat(((GatewayException) e).code()).isEqualTo(ErrorCode.RETRYABLE_UNAVAILABLE));
    }

    @Test
    void T_SEC_07_callBudgetExceededThenRunHaltedDurably() {
        DurableRunGuard g = guard(2, Duration.ofHours(1), 1000);
        RunClaims r = run("off");
        g.admit(r, READ);
        g.admit(r, READ);
        halted(() -> g.admit(r, READ));
        assertThat(durable.status(NS, r.runId()).reason()).isEqualTo("BUDGET_EXCEEDED"); // written to the ledger
        assertThat(g.halted(r)).isTrue(); // a budget halt applies even in off (budgets are on in every condition)
    }

    @Test
    void T_SEC_07_wallTimeAndCostUnitsAreBudgetsToo() {
        DurableRunGuard wall = guard(100, Duration.ofMinutes(30), 1000);
        RunClaims a = run("full");
        wall.admit(a, READ);
        now.set(T0.plus(Duration.ofMinutes(31)));
        halted(() -> wall.admit(a, READ));

        now.set(T0);
        DurableRunGuard cost = guard(100, Duration.ofHours(1), 10);
        RunClaims b = run("full");
        cost.admit(b, WRITE); // 5
        cost.admit(b, WRITE); // 10
        halted(() -> cost.admit(b, READ)); // 11 > 10
    }

    @Test
    void T_SEC_07_supervisorHaltBlocksMonitorAndFullNotOff() {
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        for (String c : new String[] {"monitor", "full", "off"}) {
            RunClaims r = run(c);
            g.admit(r, READ);
            g.halt(NS, r.runId(), "INVARIANT_VIOLATION", "I10");
            assertThat(g.halted(r)).as(c).isEqualTo(!"off".equals(c)); // ADR-014: no kill switch in off
        }
    }

    @Test
    void T_SEC_07_redisDownTheDurableHaltStillBlocks() {
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        g.admit(r, READ);
        g.halt(NS, r.runId(), "OPERATOR", null);
        store.down = true;
        halted(() -> g.admit(r, READ)); // the ledger says HALTED
        assertThat(g.halted(r)).isTrue();
        RunClaims active = run("full");
        unavailable(() -> g.admit(active, READ)); // not halted, but the budget can't be counted: fail closed
        durable.down = true;
        unavailable(() -> g.admit(r, READ)); // both down: nothing is let through
    }

    @Test
    void OM_12_aRedisRestartForgetsNoHalt() {
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("monitor");
        g.admit(r, READ);
        g.halt(NS, r.runId(), "OPERATOR", null);
        store.wipe(); // Redis restarted without persistence
        halted(() -> { g.admit(r, READ); if (g.halted(r)) throw new GatewayException(ErrorCode.RUN_HALTED, "halted"); });
        assertThat(store.haltReason(r.runId())).isEqualTo("OPERATOR"); // re-mirrored from the ledger on the cold call
    }

    @Test
    void OM_12_aLedgerBlipOnTheColdCallIsRetriedOnTheNextCall() {
        // security review (HIGH): the re-mirror must not hang on calls == 1; until the ledger answered once, ask again.
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        g.admit(r, READ);
        g.halt(NS, r.runId(), "OPERATOR", null);
        store.wipe();
        durable.down = true;
        unavailable(() -> g.admit(r, READ)); // cold call, ledger blip: denied, nothing marked as mirrored
        durable.down = false;
        g.admit(r, READ); // second call after the restart: mirrors now
        assertThat(g.halted(r)).isTrue();
        int reads = durable.statusReads.get();
        g.admit(r, READ);
        assertThat(durable.statusReads.get()).isEqualTo(reads); // once mirrored, no ledger read per call
    }

    @Test
    void OM_12_wallTimeCountsFromTheLedgersRunCreationNotFromRedis() {
        // security review (MEDIUM): a Redis restart must not extend the run's wall-clock budget.
        DurableRunGuard g = guard(100, Duration.ofMinutes(30), 1000);
        RunClaims r = run("full");
        durable.created(r.runId(), T0);
        g.admit(r, READ);
        now.set(T0.plus(Duration.ofMinutes(31)));
        store.wipe();
        halted(() -> g.admit(r, READ));
    }

    @Test
    void OM_12_admitReturnsTheHaltReadInTheSameStep() {
        // contract review: the pipeline applies the halt admit() saw; a restart between two reads can't hide it.
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        g.admit(r, READ);
        g.halt(NS, r.runId(), "OPERATOR", null);
        assertThat(g.admit(r, READ).haltedIn("full")).isTrue();
        store.wipe(); // restart: the cold call gets the halt from the ledger and returns it
        assertThat(g.admit(r, READ).haltedIn("full")).isTrue();
        assertThat(g.admit(r, READ).haltedIn("off")).isFalse(); // ADR-014: no kill switch in off
    }

    @Test
    void OM_12_withoutTheMirrorMarkerTheLedgerAnswers() {
        // contract review: "no halt key" means nothing unless the mirror marker says the store was loaded.
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        g.admit(r, READ);
        durable.halt(NS, r.runId(), "OPERATOR", null); // halted in the ledger only
        store.dropMarker(r.runId());
        assertThat(g.halted(r)).isTrue();
        assertThat(g.admit(r, READ).haltedIn("full")).isTrue(); // admit re-mirrors and sees it too
    }

    @Test
    void OM_12_aNewGatewayInstanceSeesBudgetsAndHalts() {
        DurableRunGuard first = guard(3, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        first.admit(r, READ);
        first.admit(r, READ);
        DurableRunGuard restarted = guard(3, Duration.ofHours(1), 1000); // same store + ledger, fresh JVM state
        restarted.admit(r, READ);
        halted(() -> restarted.admit(r, READ));
        RunClaims s = run("full");
        first.halt(NS, s.runId(), "OPERATOR", null);
        assertThat(restarted.halted(s)).isTrue();
    }

    @Test
    void OM_12_haltIsDurableFirstAndRedisFailureAsksForARetry() {
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        store.down = true;
        unavailable(() -> g.halt(NS, r.runId(), "OPERATOR", null));
        assertThat(durable.status(NS, r.runId()).halted()).isTrue(); // the authoritative write already happened
        store.down = false;
        assertThatCode(() -> g.halt(NS, r.runId(), "INVARIANT_VIOLATION", "I9")).doesNotThrowAnyException();
        assertThat(store.haltReason(r.runId())).isEqualTo("OPERATOR"); // first reason kept, like the ledger
    }

    @Test
    void OM_12_policyLockIsExclusiveAcrossInstancesAndReleased() {
        DurableRunGuard a = guard(100, Duration.ofHours(1), 1000);
        DurableRunGuard b = guard(100, Duration.ofHours(1), 1000);
        UUID run = UUID.randomUUID();
        try (RunGuard.Lock held = a.policyLock(run)) {
            unavailable(() -> b.policyLock(run).close()); // another instance can't judge the same run concurrently
        }
        assertThatCode(() -> b.policyLock(run).close()).doesNotThrowAnyException();
        store.down = true;
        unavailable(() -> a.policyLock(run).close());
    }

    @Test
    void OM_12_messageBudgetIsPerRunAndLookedUpOnce() {
        DurableRunGuard g = guard(100, Duration.ofHours(1), 1000);
        RunClaims r = run("full");
        java.util.concurrent.atomic.AtomicInteger lookups = new java.util.concurrent.atomic.AtomicInteger();
        assertThat(g.tryConsumeMessage(r, () -> { lookups.incrementAndGet(); return 1; })).isTrue();
        assertThat(g.tryConsumeMessage(r, () -> { lookups.incrementAndGet(); return 1; })).isFalse();
        assertThat(lookups.get()).isEqualTo(1);
        store.down = true;
        unavailable(() -> g.tryConsumeMessage(r, () -> 1));
    }
}
