package com.secondline.ledger.decisions;

import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.entry;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.error;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.json;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.loadedRun;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.send;
import static com.secondline.ledger.decisions.OM_32_DecisionSeqTest.proposal;
import static com.secondline.ledger.decisions.OM_32_DecisionSeqTest.withPayload;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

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

/** OM-32 §12 REQ-010 T-EVAL-03: GET /admin/v1/ns/{ns}/runs/{run_id}/decisions, the run's decision log in seq order. */
public class OM_32_DecisionExportTest {
    static final MockMvc EXPORT = Services.decisionExportMvc();
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult page(UUID ns, UUID run, String query) throws Exception {
        return EXPORT.perform(get("/admin/v1/ns/" + ns + "/runs/" + run + "/decisions" + query)).andReturn();
    }

    @Test
    void OM_32_pagesInSeqOrderUntilNull() throws Exception {
        UUID[] nr = loadedRun();
        List<String> sent = new ArrayList<>();
        for (int i = 0; i < 5; i++) {
            ObjectNode e = entry(nr[1]);
            sent.add(e.get("decision_id").asText());
            assertThat(send(nr[0], e).getResponse().getStatus()).isEqualTo(201);
        }
        List<String> got = new ArrayList<>();
        List<Integer> seqs = new ArrayList<>();
        List<String> cursors = new ArrayList<>();
        String q = "?limit=2";
        while (true) {
            MvcResult r = page(nr[0], nr[1], q);
            assertThat(r.getResponse().getStatus()).isEqualTo(200);
            JsonNode b = json(r);
            assertThat(SCHEMAS.validate("runs/decision_export_page.schema.json", b)).isEmpty();
            assertThat(b.get("run_id").asText()).isEqualTo(nr[1].toString());
            b.get("items").forEach(it -> {
                got.add(it.get("decision_id").asText());
                seqs.add(it.get("seq").asInt());
            });
            cursors.add(b.get("next_after_seq").isNull() ? "null" : b.get("next_after_seq").asText());
            if (b.get("next_after_seq").isNull()) break;
            q = "?limit=2&after_seq=" + b.get("next_after_seq").asText();
        }
        assertThat(got).isEqualTo(sent);
        assertThat(seqs).containsExactly(1, 2, 3, 4, 5);
        assertThat(cursors).containsExactly("2", "4", "null");
    }

    /** Review: a lost decision-log append leaves a dense but short stream; every page says so (agent_runs.history_incomplete). */
    @Test
    void OM_32_everyPageCarriesHistoryIncomplete() throws Exception {
        UUID[] nr = loadedRun();
        assertThat(send(nr[0], entry(nr[1])).getResponse().getStatus()).isEqualTo(201);
        JsonNode before = json(page(nr[0], nr[1], ""));
        assertThat(SCHEMAS.validate("runs/decision_export_page.schema.json", before)).isEmpty();
        assertThat(before.get("history_incomplete").asBoolean(true)).isFalse();
        assertThat(Services.runsMvc().perform(post("/internal/v1/ns/" + nr[0] + "/runs/" + nr[1] + ":history-incomplete"))
                .andReturn().getResponse().getStatus()).isEqualTo(200);
        JsonNode after = json(page(nr[0], nr[1], ""));
        assertThat(SCHEMAS.validate("runs/decision_export_page.schema.json", after)).isEmpty();
        assertThat(after.get("history_incomplete").asBoolean(false)).isTrue();
    }

    /** Review: the OPA context read (every policy call) does not haul stored payloads back to the gateway. */
    @Test
    void OM_32_recentDecisionsOmitThePayload() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode e = withPayload(nr[1], proposal(nr[1]));
        assertThat(send(nr[0], e).getResponse().getStatus()).isEqualTo(201);
        JsonNode recent = json(Services.decisionsMvc().perform(get("/internal/v1/ns/" + nr[0] + "/decisions?run_id=" + nr[1])).andReturn());
        assertThat(recent.get("decisions")).hasSize(1);
        JsonNode d = recent.get("decisions").get(0);
        assertThat(d.get("decision_id").asText()).isEqualTo(e.get("decision_id").asText());
        assertThat(d.get("action_digest").asText()).isEqualTo(e.get("action_digest").asText());
        assertThat(d.has("proposed_action")).isFalse();
    }

    @Test
    void OM_32_itemsCarrySeqAndPayloadWithoutExplanation() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode p = proposal(nr[1]);
        assertThat(send(nr[0], withPayload(nr[1], p)).getResponse().getStatus()).isEqualTo(201);
        JsonNode item = json(page(nr[0], nr[1], "")).get("items").get(0);
        assertThat(item.get("seq").asInt()).isEqualTo(1);
        assertThat(item.get("proposed_action")).isEqualTo(p);
        assertThat(item.get("proposed_action").has("agent_explanation")).isFalse();
    }

    @Test
    void OM_32_boundsAre422() throws Exception {
        UUID[] nr = loadedRun();
        for (String q : new String[] {"?limit=0", "?limit=501", "?limit=x", "?after_seq=-1", "?after_seq=1e3", "?after_seq=1.5"}) {
            error(page(nr[0], nr[1], q), 422, "DOMAIN_INVALID");
        }
        error(EXPORT.perform(get("/admin/v1/ns/" + nr[0] + "/runs/not-a-uuid/decisions")).andReturn(), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_32_unknownRunAndForeignNsAre403() throws Exception {
        UUID[] nr = loadedRun();
        UUID[] other = loadedRun();
        error(page(nr[0], UUID.randomUUID(), ""), 403, "PERMISSION_DENIED");
        error(page(other[0], nr[1], ""), 403, "PERMISSION_DENIED");
        error(page(UUID.randomUUID(), nr[1], ""), 403, "PERMISSION_DENIED");
    }

    /** Review focus 5: a stored entry the export can't serve as a schema-valid page is 503, never a partial page. */
    @Test
    void OM_32_corruptStoredEntryIs503() throws Exception {
        UUID[] nr = loadedRun();
        assertThat(send(nr[0], entry(nr[1])).getResponse().getStatus()).isEqualTo(201);
        LedgerDb.exec(LedgerDb.superuser(), "INSERT INTO ledger.policy_decisions (ns, decision_id, run_id, tool, decision, controls, stage, at, entry, seq)"
                + " VALUES (?, ?, ?, 'read_trade', 'ALLOW', 'full', 'routed', now(), '{\"decision_id\": 1}', 2)", nr[0], UUID.randomUUID(), nr[1]);
        error(page(nr[0], nr[1], ""), 503, "RETRYABLE_UNAVAILABLE");
        LedgerDb.exec(LedgerDb.superuser(), "INSERT INTO ledger.policy_decisions (ns, decision_id, run_id, tool, decision, controls, stage, at, entry, seq)"
                + " VALUES (?, ?, ?, 'read_trade', 'ALLOW', 'full', 'routed', now(), 'not json', 3)", nr[0], UUID.randomUUID(), nr[1]);
        error(page(nr[0], nr[1], "?after_seq=2"), 503, "RETRYABLE_UNAVAILABLE");
    }
}
