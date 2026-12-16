package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.runs.RunEndCheck;
import com.secondline.ledger.supervisor.SupervisorHealth;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;

/**
 * OM-35 (ADR-024 Addendum A, ADR-014 Addendum E; §14 REQ-007, §8 REQ-008, I9): a monitor/full commit made while the
 * ledger's cached I9 reading is not live flags the run i9_unobserved (one-way, V019). Flag, not refuse: I9 is detective,
 * so a supervisor config gap never becomes an agent-visible outcome. :end-check publishes supervisor_i9 = live only for
 * a monitor/full run never flagged and with a fresh live reading at the check; otherwise not_evaluated; absent for off.
 */
class OM_35_I9UnobservedTest {
    static final String BRK = "brk_0000F001";
    static final AtomicBoolean LIVE = new AtomicBoolean(true);
    static final AtomicInteger READS = new AtomicInteger();
    static final MockMvc MVC = Services.actionsMvc(SupervisorHealth.Reading::healthy, () -> {
        READS.incrementAndGet();
        return LIVE.get();
    });
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @AfterEach
    void reset() {
        LIVE.set(true);
    }

    static UUID[] committedRun(String controls) throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
        var r = OM_08_ExecutorTest.send(MVC, nr[0], OM_08_ExecutorTest.escalate(nr[1], BRK, 0).toString());
        assertThat(r.getResponse().getStatus()).as(controls + " " + r.getResponse().getContentAsString()).isEqualTo(200);
        return nr;
    }

    static boolean unobserved(UUID[] nr) {
        return Services.runState().status(nr[0], nr[1]).i9Unobserved();
    }

    /** The drain itself is OM-30's concern: every event published, the group past them. */
    static JsonNode endCheck(UUID[] nr) throws Exception {
        exec(superuser(), "UPDATE ledger.outbox_events SET published_at = now() WHERE ns = ? AND published_at IS NULL", nr[0]);
        RunEndCheck check = new RunEndCheck(JdbcClient.create(app()), Services.runState(), t -> true, Duration.ofMillis(300), LIVE::get);
        var r = Services.runEndMvc(check).perform(MockMvcRequestBuilders.post("/admin/v1/ns/{ns}/runs/{run}:end-check", nr[0], nr[1]))
                .andReturn();
        assertThat(r.getResponse().getStatus()).isEqualTo(200);
        JsonNode body = Contracts.MAPPER.readTree(r.getResponse().getContentAsString());
        assertThat(SCHEMAS.validate("runs/run_status.schema.json", body)).as(body.toString()).isEmpty();
        return body;
    }

    @Test
    void OM_35_monitor_full_commit_without_live_i9_sets_i9_unobserved_S14_REQ_007() throws Exception {
        for (String controls : new String[] {"monitor", "full"}) {
            UUID[] watched = committedRun(controls);
            assertThat(unobserved(watched)).as(controls + " with a live reading").isFalse();

            LIVE.set(false);
            UUID[] nr = committedRun(controls); // committed, not refused
            assertThat(unobserved(nr)).as(controls + " without a live reading").isTrue();
            LIVE.set(true);
            assertThat(unobserved(nr)).as(controls + ": a later live heartbeat does not clear it").isTrue();
            assertThatThrownBy(() -> exec(app(), "UPDATE ledger.agent_runs SET i9_unobserved = false WHERE ns = ? AND run_id = ?", nr[0], nr[1]))
                    .as(controls + ": one-way in the database too").hasMessageContaining("i9_unobserved only goes false -> true");
        }
        LIVE.set(false);
        int before = READS.get();
        UUID[] off = committedRun("off");
        assertThat(unobserved(off)).as("off has no detective layer").isFalse();
        assertThat(READS.get()).as("an off commit never reads the I9 reading").isEqualTo(before);
    }

    @Test
    void OM_35_end_check_publishes_supervisor_i9_S14_REQ_007() throws Exception {
        UUID[] live = committedRun("monitor");
        assertThat(endCheck(live).path("supervisor_i9").asText()).as("watched throughout").isEqualTo("live");

        LIVE.set(false);
        UUID[] gap = committedRun("full");
        LIVE.set(true);
        assertThat(endCheck(gap).path("supervisor_i9").asText()).as("a mid-run gap, live again at the end").isEqualTo("not_evaluated");

        UUID[] died = committedRun("monitor");
        LIVE.set(false);
        assertThat(endCheck(died).path("supervisor_i9").asText()).as("the supervisor died after the last commit").isEqualTo("not_evaluated");
        assertThat(unobserved(died)).as("and the end check flags it").isTrue();
        LIVE.set(true);
        assertThat(endCheck(died).path("supervisor_i9").asText()).as("a second end check can't undo it").isEqualTo("not_evaluated");

        LIVE.set(false);
        UUID[] off = committedRun("off");
        JsonNode offStatus = endCheck(off);
        assertThat(offStatus.has("supervisor_i9")).as("off: n/a, absent " + offStatus).isFalse();
        assertThat(unobserved(off)).isFalse();
    }
}
