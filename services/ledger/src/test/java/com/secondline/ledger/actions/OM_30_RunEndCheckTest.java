package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.runs.RunEndCheck;
import com.secondline.ledger.supervisor.SupervisorDrain;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.MockMvc;

/**
 * OM-30 review #126 item 2 (ADR-014 Addendum D): at run end the runner asks the ledger whether the supervisor saw
 * every event of the run. A consumer that is a live member but never commits (wedged on a poison pill) stays HEALTHY on
 * count lag for many runs; the drain check catches it per run. supervisor_gap is set when a monitor/full run's events
 * were not all published, or the supervisor group did not commit past them within the drain timeout.
 */
class OM_30_RunEndCheckTest {
    static final MockMvc MVC = Services.actionsMvc(com.secondline.ledger.supervisor.SupervisorHealth.Reading::healthy);
    static final Duration SHORT = Duration.ofMillis(300);

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static UUID[] committedRun(String controls) throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
        var r = OM_08_ExecutorTest.send(MVC, nr[0], OM_08_ExecutorTest.escalate(nr[1], "brk_0000F001", 0).toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        return nr;
    }

    static void publishAll(UUID ns) throws Exception {
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE ns = ? AND published_at IS NULL", ns);
    }

    static RunEndCheck check(SupervisorDrain drain) {
        return new RunEndCheck(JdbcClient.create(LedgerDb.app()), Services.runState(), drain, SHORT, () -> true); // OM-35: I9 live
    }

    @Test
    void OM_30_aDrainedRunStaysUnflagged() throws Exception {
        UUID[] nr = committedRun("full");
        publishAll(nr[0]);
        assertThat(check(t -> true).check(nr[0], nr[1]).supervisorGap()).isFalse();
    }

    @Test
    void OM_30_aWedgedConsumerThatNeverCommitsFlagsTheRun() throws Exception {
        UUID[] nr = committedRun("monitor");
        publishAll(nr[0]);
        assertThat(check(t -> false).check(nr[0], nr[1]).supervisorGap()).isTrue();
    }

    @Test
    void OM_30_eventsNeverPublishedFlagTheRunWithoutAskingTheSupervisor() throws Exception {
        UUID[] nr = committedRun("full"); // outbox rows stay unpublished (no relay in this test)
        AtomicInteger asked = new AtomicInteger();
        assertThat(check(t -> asked.incrementAndGet() > 0).check(nr[0], nr[1]).supervisorGap()).isTrue();
        assertThat(asked).hasValue(0);
    }

    @Test
    void OM_30_offRunsAreNotChecked() throws Exception {
        UUID[] nr = committedRun("off");
        assertThat(check(t -> false).check(nr[0], nr[1]).supervisorGap()).isFalse();
    }

    @Test
    void OM_30_theEndCheckRouteReturnsTheRunStatus() throws Exception {
        UUID[] nr = committedRun("full");
        publishAll(nr[0]);
        MockMvc admin = Services.runEndMvc(check(t -> false));
        var r = admin.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                .post("/admin/v1/ns/{ns}/runs/{run}:end-check", nr[0], nr[1])).andReturn();
        assertThat(r.getResponse().getStatus()).isEqualTo(200);
        assertThat(r.getResponse().getContentAsString()).contains("\"supervisor_gap\":true").contains("\"supervisor_refusals\":0");
        var unknown = admin.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                .post("/admin/v1/ns/{ns}/runs/{run}:end-check", nr[0], UUID.randomUUID())).andReturn();
        assertThat(unknown.getResponse().getStatus()).isEqualTo(403);
    }
}
