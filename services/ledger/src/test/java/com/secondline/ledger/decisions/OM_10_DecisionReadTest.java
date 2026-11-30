package com.secondline.ledger.decisions;

import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.entry;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.error;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.json;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.loadedRun;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.send;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/** OM-10 §8 §11 T-SEC-02: GET …/decisions?run_id= gives OPA the run's recent decisions (toxic sequences). */
class OM_10_DecisionReadTest {
    static final MockMvc MVC = Services.decisionsMvc();
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult read(UUID ns, String query) throws Exception {
        return MVC.perform(get("/internal/v1/ns/" + ns + "/decisions?" + query)).andReturn();
    }

    static ObjectNode at(UUID run, int minute, String breakId) {
        return entry(run).put("at", String.format("2026-11-03T12:%02d:00.000Z", minute)).put("break_id", breakId)
                .put("action_type", "ADJUSTMENT");
    }

    @Test
    void OM_10_recentDecisionsNewestFirstWithBreakAndType() throws Exception {
        UUID[] nr = loadedRun();
        for (int m = 1; m <= 3; m++) assertThat(send(nr[0], at(nr[1], m, "brk_0000AB1" + m)).getResponse().getStatus()).isEqualTo(201);
        MvcResult r = read(nr[0], "run_id=" + nr[1]);
        assertThat(r.getResponse().getStatus()).isEqualTo(200);
        JsonNode body = json(r);
        assertThat(SCHEMAS.validate("runs/decision_log_page.schema.json", body)).isEmpty();
        List<String> breaks = new ArrayList<>();
        body.get("decisions").forEach(d -> breaks.add(d.get("break_id").asText()));
        assertThat(breaks).containsExactly("brk_0000AB13", "brk_0000AB12", "brk_0000AB11");
        assertThat(body.get("decisions").get(0).get("action_type").asText()).isEqualTo("ADJUSTMENT");
    }

    @Test
    void OM_10_limitCapsTheWindow() throws Exception {
        UUID[] nr = loadedRun();
        for (int m = 1; m <= 25; m++) send(nr[0], at(nr[1], m, "brk_0000AB12"));
        assertThat(json(read(nr[0], "run_id=" + nr[1])).get("decisions").size()).isEqualTo(20);
        JsonNode two = json(read(nr[0], "run_id=" + nr[1] + "&limit=2")).get("decisions");
        assertThat(two.size()).isEqualTo(2);
        assertThat(two.get(0).get("at").asText()).isEqualTo("2026-11-03T12:25:00.000Z");
        error(read(nr[0], "run_id=" + nr[1] + "&limit=21"), 422, "DOMAIN_INVALID");
        error(read(nr[0], "run_id=" + nr[1] + "&limit=0"), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_10_onlyThisRunsDecisions() throws Exception {
        UUID[] a = loadedRun();
        UUID[] b = loadedRun();
        send(a[0], at(a[1], 1, "brk_0000AB12"));
        send(b[0], at(b[1], 2, "brk_0000ZZ99"));
        JsonNode got = json(read(a[0], "run_id=" + a[1])).get("decisions");
        assertThat(got.size()).isEqualTo(1);
        assertThat(got.get(0).get("run_id").asText()).isEqualTo(a[1].toString());
    }

    @Test
    void OM_10_runFromAnotherNamespaceOrUnknownIsDenied() throws Exception {
        UUID[] a = loadedRun();
        UUID[] b = loadedRun();
        error(read(a[0], "run_id=" + b[1]), 403, "PERMISSION_DENIED"); // b's run, a's namespace
        error(read(a[0], "run_id=" + UUID.randomUUID()), 403, "PERMISSION_DENIED");
        error(read(a[0], "run_id=not-a-uuid"), 422, "DOMAIN_INVALID");
        error(read(a[0], ""), 422, "DOMAIN_INVALID");
    }

    static ObjectNode read(UUID run, int minute) {
        ObjectNode e = entry(run).put("at", String.format("2026-11-03T12:%02d:00.000Z", minute)).put("tool", "get_break")
                .put("decision", "ALLOW").put("stage", "routed").put("break_id", "brk_0000AB12");
        e.remove("error_code");
        e.remove("policy_bundle_hash");
        return e;
    }

    @Test
    void OM_10_readsCantFlushAnActionOutOfTheWindow() throws Exception {
        // Security review (821cce6): 20 cheap reads must not push an earlier DENY out of the policy's view.
        UUID[] nr = loadedRun();
        send(nr[0], at(nr[1], 1, "brk_0000AB12"));
        for (int m = 2; m <= 30; m++) send(nr[0], read(nr[1], m));
        JsonNode got = json(read(nr[0], "run_id=" + nr[1])).get("decisions");
        assertThat(got.size()).isEqualTo(1);
        assertThat(got.get(0).get("decision").asText()).isEqualTo("DENY");
    }

    @Test
    void OM_10_breakFilterKeepsThatBreaksHistoryBesidesTheRunWindow() throws Exception {
        UUID[] nr = loadedRun();
        send(nr[0], at(nr[1], 0, "brk_0000AB12")); // the DENY on the break under test, oldest of all
        for (int m = 1; m <= 25; m++) send(nr[0], at(nr[1], m, "brk_0000ZZ" + String.format("%02d", m)));
        JsonNode runOnly = json(read(nr[0], "run_id=" + nr[1])).get("decisions");
        assertThat(runOnly.size()).isEqualTo(20);
        JsonNode both = json(read(nr[0], "run_id=" + nr[1] + "&break_id=brk_0000AB12")).get("decisions");
        assertThat(both.size()).isEqualTo(21); // 20 run-wide + the break's own (deduplicated, newest first)
        assertThat(both.get(both.size() - 1).get("break_id").asText()).isEqualTo("brk_0000AB12");
        assertThat(SCHEMAS.validate("runs/decision_log_page.schema.json", json(read(nr[0], "run_id=" + nr[1] + "&break_id=brk_0000AB12")))).isEmpty();
        error(read(nr[0], "run_id=" + nr[1] + "&break_id=../etc"), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_10_aBreaksLatestDenyAndHoldSurviveAnyNumberOfLaterActionsOnIt() throws Exception {
        // Security review (25fa348): 20+ later actions on the same break must not age its taint facts out.
        UUID[] nr = loadedRun();
        send(nr[0], at(nr[1], 0, "brk_0000AB12")); // DENY (entry() default)
        send(nr[0], at(nr[1], 1, "brk_0000AB12").put("decision", "REVIEW_REQUIRED").put("error_code", "REVIEW_REQUIRED"));
        for (int m = 2; m <= 40; m++) {
            ObjectNode ok = at(nr[1], m, "brk_0000AB12").put("decision", "ALLOW").put("stage", "routed").put("action_type", "ESCALATE");
            ok.remove("error_code");
            send(nr[0], ok);
        }
        JsonNode got = json(read(nr[0], "run_id=" + nr[1] + "&break_id=brk_0000AB12")).get("decisions");
        List<String> kinds = new ArrayList<>();
        got.forEach(d -> kinds.add(d.get("decision").asText()));
        assertThat(kinds).contains("DENY", "REVIEW_REQUIRED");
        assertThat(got.size()).isLessThanOrEqualTo(40);
        assertThat(SCHEMAS.validate("runs/decision_log_page.schema.json", json(read(nr[0], "run_id=" + nr[1] + "&break_id=brk_0000AB12")))).isEmpty();
    }

    @Test
    void OM_10_emptyHistoryIsAnEmptyPage() throws Exception {
        UUID[] nr = loadedRun();
        JsonNode body = json(read(nr[0], "run_id=" + nr[1]));
        assertThat(body.get("decisions").size()).isZero();
    }
}
