package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.export.StateHash;
import com.secondline.ledger.supervisor.SupervisorHealth;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-30 (ADR-014 Addendum D, §12 §7, REQ-008 NFR-03 RSK-08): with no live supervisor, or one lagging past the bound, a
 * monitor/full run writes nothing (fail closed, RETRYABLE_UNAVAILABLE, no receipt). The refusal is counted
 * (supervisor_refusals), not flagged: nothing committed unwatched (review #126). It is not halted: once the supervisor
 * is back, the same action commits. Off has no detective layer by design and is untouched. With no Kafka at all, nothing can watch:
 * the write proceeds and the run is flagged.
 */
class OM_30_SupervisorGateTest {
    static final String BRK = "brk_0000F001";
    static final AtomicReference<SupervisorHealth.Reading> HEALTH =
            new AtomicReference<>(SupervisorHealth.Reading.healthy());
    static final MockMvc MVC = Services.actionsMvc(HEALTH::get);

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static String snapshot(UUID ns) throws Exception {
        return StateHash.of(Services.exporter().export(ns)) + "|"
                + query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE ns = ?", ns) + "|"
                + query(app(), "SELECT count(*)::text FROM ledger.outbox_events WHERE ns = ?", ns);
    }

    static MvcResult escalate(UUID[] nr) throws Exception {
        return OM_08_ExecutorTest.send(MVC, nr[0], OM_08_ExecutorTest.escalate(nr[1], BRK, 0).toString());
    }

    static boolean gap(UUID[] nr) {
        return Services.runState().status(nr[0], nr[1]).supervisorGap();
    }

    static int refusals(UUID[] nr) {
        return Services.runState().status(nr[0], nr[1]).json().get("supervisor_refusals").asInt();
    }

    @Test
    void OM_30_aLaggingSupervisorStopsMonitorAndFullWritesAndCountsTheRefusal() throws Exception {
        for (String controls : new String[] {"monitor", "full"}) {
            UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
            String before = snapshot(nr[0]);
            HEALTH.set(SupervisorHealth.Reading.unhealthy("consumer group sl-supervisor 1500 records behind (> 1000)"));
            try {
                MvcResult r = escalate(nr);
                assertThat(r.getResponse().getStatus()).as(controls).isEqualTo(503);
                assertThat(OM_08_ExecutorTest.code(r)).as(controls).isEqualTo("RETRYABLE_UNAVAILABLE");
            } finally {
                HEALTH.set(SupervisorHealth.Reading.healthy());
            }
            assertThat(snapshot(nr[0])).as(controls + ": no mutation, no receipt, no event").isEqualTo(before);
            // review #126 item 1: nothing committed unwatched, so the run is NOT excluded; the refusal is counted
            // (reported per arm, never a reason to exclude: exclusion would fall only on monitor/full)
            assertThat(gap(nr)).as(controls).isFalse();
            assertThat(refusals(nr)).as(controls).isEqualTo(1);
            assertThat(Services.runState().status(nr[0], nr[1]).halted()).as(controls + ": not halted").isFalse();

            // the supervisor is back: the same action commits; refused-then-recovered ends unflagged with 1 refusal
            MvcResult ok = escalate(nr);
            assertThat(ok.getResponse().getStatus()).as(controls + " " + ok.getResponse().getContentAsString()).isEqualTo(200);
            assertThat(gap(nr)).as(controls).isFalse();
            assertThat(refusals(nr)).as(controls).isEqualTo(1);
        }
    }

    @Test
    void OM_30_aHealthySupervisorLeavesTheRunUnflagged() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        assertThat(escalate(nr).getResponse().getStatus()).isEqualTo(200);
        assertThat(gap(nr)).isFalse();
    }

    @Test
    void OM_30_offRunsAreNeitherGatedNorFlagged() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        HEALTH.set(SupervisorHealth.Reading.unhealthy("no member in consumer group sl-supervisor"));
        try {
            assertThat(escalate(nr).getResponse().getStatus()).isEqualTo(200);
        } finally {
            HEALTH.set(SupervisorHealth.Reading.healthy());
        }
        assertThat(gap(nr)).isFalse();
    }

    @Test
    void OM_30_withoutKafkaNothingWatchesSoTheRunIsFlaggedButWrites() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        HEALTH.set(SupervisorHealth.Reading.notConfigured());
        try {
            assertThat(escalate(nr).getResponse().getStatus()).isEqualTo(200);
        } finally {
            HEALTH.set(SupervisorHealth.Reading.healthy());
        }
        assertThat(gap(nr)).isTrue();
    }

    @Test
    void OM_30_theFlagOnlyGoesFalseToTrue() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        Services.runState().markSupervisorGap(nr[0], nr[1]);
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.agent_runs SET supervisor_gap = false WHERE run_id = ?", nr[1]))
                .hasMessageContaining("supervisor_gap only goes false -> true");
        assertThat(Services.runState().status(nr[0], nr[1]).json().get("supervisor_gap").asBoolean()).isTrue();
    }

    @Test
    void OM_30_refusalsOnlyCountUp() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        assertThat(refusals(nr)).isZero();
        Services.runState().countSupervisorRefusal(nr[0], nr[1]);
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.agent_runs SET supervisor_refusals = 0 WHERE run_id = ?", nr[1]))
                .hasMessageContaining("supervisor_refusals only count up");
        assertThat(refusals(nr)).isEqualTo(1);
    }
}
