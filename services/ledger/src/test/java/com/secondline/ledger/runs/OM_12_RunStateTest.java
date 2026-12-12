package com.secondline.ledger.runs;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.error;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.json;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.loadedRun;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.Services;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-12 §11 §8 (REQ-008 T-SEC-07, ADR-014 Addendum B): a run's control state is durable in agent_runs, halts are
 * monotonic and never undo commits, and RunState.requireActive is the check OM-08's commit calls.
 */
class OM_12_RunStateTest {
    static final MockMvc RUNS = Services.runsMvc();
    static final MockMvc DECISIONS = Services.decisionsMvc();
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult status(UUID ns, UUID run) throws Exception {
        return RUNS.perform(get("/internal/v1/ns/" + ns + "/runs/" + run)).andReturn();
    }

    static MvcResult halt(UUID ns, UUID run, String body) throws Exception {
        return RUNS.perform(post("/internal/v1/ns/" + ns + "/runs/" + run + ":halt")
                .contentType(MediaType.APPLICATION_JSON).content(body)).andReturn();
    }

    static JsonNode ok(MvcResult r) throws Exception {
        assertThat(r.getResponse().getStatus()).isEqualTo(200);
        JsonNode b = json(r);
        assertThat(SCHEMAS.validate("runs/run_status.schema.json", b)).isEmpty();
        return b;
    }

    @Test
    void OM_12_newRunIsActiveWithCompleteHistory() throws Exception {
        UUID[] nr = loadedRun();
        JsonNode s = ok(status(nr[0], nr[1]));
        assertThat(s.get("status").asText()).isEqualTo("ACTIVE");
        assertThat(s.get("history_incomplete").asBoolean()).isFalse();
    }

    @Test
    void T_SEC_07_haltIsDurableAndTheFirstReasonIsKept() throws Exception {
        UUID[] nr = loadedRun();
        JsonNode h = ok(halt(nr[0], nr[1], "{\"reason\":\"INVARIANT_VIOLATION\",\"invariant\":\"I10\"}"));
        assertThat(h.get("status").asText()).isEqualTo("HALTED");
        assertThat(h.get("halt_reason").asText()).isEqualTo("INVARIANT_VIOLATION");
        JsonNode again = ok(halt(nr[0], nr[1], "{\"reason\":\"OPERATOR\"}"));
        assertThat(again.get("halt_reason").asText()).isEqualTo("INVARIANT_VIOLATION");
        assertThat(again.get("halted_at").asText()).isEqualTo(h.get("halted_at").asText());
        assertThat(ok(status(nr[0], nr[1])).get("status").asText()).isEqualTo("HALTED");
    }

    @Test
    void OM_12_badHaltBodyIs422AndUnknownRunIs403() throws Exception {
        UUID[] nr = loadedRun();
        error(halt(nr[0], nr[1], "{\"reason\":\"INVARIANT_VIOLATION\"}"), 422, "DOMAIN_INVALID");
        error(halt(nr[0], nr[1], "{\"reason\":\"OPERATOR\",\"note\":\"x\"}"), 422, "DOMAIN_INVALID");
        error(halt(nr[0], nr[1], "not json"), 422, "DOMAIN_INVALID");
        error(halt(nr[0], UUID.randomUUID(), "{\"reason\":\"OPERATOR\"}"), 403, "PERMISSION_DENIED");
        UUID[] other = loadedRun();
        error(halt(other[0], nr[1], "{\"reason\":\"OPERATOR\"}"), 403, "PERMISSION_DENIED"); // run of another ns
        error(status(UUID.randomUUID(), nr[1]), 403, "PERMISSION_DENIED");
        assertThat(ok(status(nr[0], nr[1])).get("status").asText()).isEqualTo("ACTIVE"); // nothing was written
    }

    @Test
    void OM_12_theDatabaseRefusesToResumeOrToForgetAGap() throws Exception {
        UUID[] nr = loadedRun();
        ok(halt(nr[0], nr[1], "{\"reason\":\"OPERATOR\"}"));
        ok(RUNS.perform(post("/internal/v1/ns/" + nr[0] + "/runs/" + nr[1] + ":history-incomplete")).andReturn());
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.agent_runs SET status = 'ACTIVE' WHERE run_id = ?", nr[1]))
                .hasMessageContaining("a halted run stays halted");
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.agent_runs SET history_incomplete = false WHERE run_id = ?", nr[1]))
                .hasMessageContaining("history_incomplete only goes false");
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.agent_runs SET controls = 'off' WHERE run_id = ?", nr[1]))
                .hasMessageContaining("permission denied");
        assertThat(query(app(), "SELECT status || '/' || controls FROM ledger.agent_runs WHERE run_id = ?", nr[1]))
                .isEqualTo("HALTED/full");
    }

    @Test
    void OM_12_historyIncompleteReachesThePolicyContext() throws Exception {
        UUID[] nr = loadedRun();
        JsonNode before = json(DECISIONS.perform(get("/internal/v1/ns/" + nr[0] + "/decisions?run_id=" + nr[1])).andReturn());
        assertThat(before.get("history_incomplete").asBoolean()).isFalse();
        JsonNode s = ok(RUNS.perform(post("/internal/v1/ns/" + nr[0] + "/runs/" + nr[1] + ":history-incomplete")).andReturn());
        assertThat(s.get("history_incomplete").asBoolean()).isTrue();
        JsonNode after = json(DECISIONS.perform(get("/internal/v1/ns/" + nr[0] + "/decisions?run_id=" + nr[1])).andReturn());
        assertThat(SCHEMAS.validate("runs/decision_log_page.schema.json", after)).isEmpty();
        assertThat(after.get("history_incomplete").asBoolean()).isTrue();
    }

    @Test
    void OM_12_requireActiveIsTheCommitTimeCheck() throws Exception {
        UUID[] nr = loadedRun();
        RunState runs = Services.runState();
        assertThatCode(() -> runs.requireActive(nr[0], nr[1])).doesNotThrowAnyException();
        ok(halt(nr[0], nr[1], "{\"reason\":\"BUDGET_EXCEEDED\"}"));
        assertThatThrownBy(() -> runs.requireActive(nr[0], nr[1])).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(ErrorCode.RUN_HALTED));
        assertThatThrownBy(() -> runs.requireActive(nr[0], UUID.randomUUID())).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(ErrorCode.PERMISSION_DENIED));
    }

    @Test
    void T_SEC_07_aHaltNeverUndoesEarlierCommits() throws Exception {
        UUID[] nr = loadedRun();
        String before = com.secondline.ledger.export.StateHash.of(Services.exporter().export(nr[0]));
        ok(halt(nr[0], nr[1], "{\"reason\":\"OPERATOR\"}"));
        assertThat(com.secondline.ledger.export.StateHash.of(Services.exporter().export(nr[0]))).isEqualTo(before);
    }
}
