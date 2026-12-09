package com.secondline.ledger.onpath;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.error;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.json;
import static com.secondline.ledger.decisions.OM_05_DecisionLogTest.loadedRun;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.sql.SQLException;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-17, SH-06 decision (h), §13 H2(3): the ledger keeps the gateway's raw per-call on-path samples, append-only, one per
 * request_id, and serves a run's samples to the harness in order. Realms (internal = gateway, admin = operator) are
 * covered for every route by T_SEC_01_LedgerRealmsTest.
 */
class OM_17_SH_06_OnPathSampleStoreTest {
    static final MockMvc MVC = Services.onPathMvc();
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static ObjectNode sample(UUID run, String onpathMs) {
        return Contracts.MAPPER.createObjectNode().put("request_id", UUID.randomUUID().toString()).put("run_id", run.toString())
                .put("tool", "read_trade").put("http_status", 200).put("controls", "full").put("onpath_ms", onpathMs)
                .put("ledger_ms", "1.250").put("decision_log_ms", "0.500").put("at", "2026-12-08T10:00:00.123Z");
    }

    static MvcResult send(UUID ns, JsonNode s) throws Exception {
        return MVC.perform(post("/internal/v1/ns/" + ns + "/onpath-samples").contentType(MediaType.APPLICATION_JSON).content(s.toString())).andReturn();
    }

    static MvcResult list(UUID ns, UUID run, String query) throws Exception {
        return MVC.perform(get("/admin/v1/ns/" + ns + "/runs/" + run + "/onpath-samples" + query)).andReturn();
    }

    @Test
    void OM_17_SH_06_a_sample_is_stored_exactly_as_sent() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode s = sample(nr[1], "7.412");
        assertThat(send(nr[0], s).getResponse().getStatus()).isEqualTo(201);
        assertThat(query(app(), "SELECT onpath_ms::text || '/' || ledger_ms::text || '/' || tool FROM ledger.onpath_samples WHERE ns = ? AND request_id = ?::uuid",
                nr[0], s.get("request_id").asText())).isEqualTo("7.412/1.250/read_trade");
    }

    @Test
    void OM_17_SH_06_not_a_sample_is_DOMAIN_INVALID() throws Exception {
        UUID[] nr = loadedRun();
        error(send(nr[0], sample(nr[1], "7.41")), 422, "DOMAIN_INVALID"); // 3 decimals, always
        ObjectNode n = sample(nr[1], "1.000");
        n.put("onpath_ms", 7.412); // a JSON number, never
        error(send(nr[0], n), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_17_SH_06_an_unregistered_run_is_PERMISSION_DENIED() throws Exception {
        UUID[] nr = loadedRun();
        error(send(nr[0], sample(UUID.randomUUID(), "1.000")), 403, "PERMISSION_DENIED");
    }

    @Test
    void OM_17_SH_06_a_replay_is_idempotent_and_other_content_is_a_conflict() throws Exception {
        UUID[] nr = loadedRun();
        ObjectNode s = sample(nr[1], "2.000");
        assertThat(send(nr[0], s).getResponse().getStatus()).isEqualTo(201);
        assertThat(send(nr[0], s).getResponse().getStatus()).isEqualTo(201);
        error(send(nr[0], s.deepCopy().put("onpath_ms", "3.000")), 409, "IDEMPOTENCY_CONFLICT");
        assertThat(query(app(), "SELECT count(*) FROM ledger.onpath_samples WHERE ns = ?", nr[0])).isEqualTo("1");
    }

    @Test
    void OM_17_SH_06_samples_are_append_only() throws Exception {
        UUID[] nr = loadedRun();
        assertThat(send(nr[0], sample(nr[1], "4.000")).getResponse().getStatus()).isEqualTo(201);
        assertThatThrownBy(() -> exec(app(), "UPDATE ledger.onpath_samples SET onpath_ms = 0 WHERE ns = ?", nr[0])).isInstanceOf(SQLException.class);
        assertThatThrownBy(() -> exec(app(), "DELETE FROM ledger.onpath_samples WHERE ns = ?", nr[0])).isInstanceOf(SQLException.class);
    }

    @Test
    void OM_17_SH_06_the_harness_reads_a_runs_samples_oldest_first_in_pages() throws Exception {
        UUID[] nr = loadedRun();
        for (int i = 1; i <= 3; i++) {
            ObjectNode s = sample(nr[1], i + ".000");
            s.put("at", "2026-12-08T10:00:0" + i + ".000Z");
            assertThat(send(nr[0], s).getResponse().getStatus()).isEqualTo(201);
        }
        JsonNode p1 = json(list(nr[0], nr[1], "?limit=2"));
        assertThat(SCHEMAS.validate("runs/onpath_sample_page.schema.json", p1)).isEmpty();
        assertThat(p1.get("samples")).hasSize(2);
        assertThat(p1.get("samples").get(0).get("onpath_ms").asText()).isEqualTo("1.000");
        JsonNode p2 = json(list(nr[0], nr[1], "?limit=2&cursor=" + p1.get("next_cursor").asText()));
        assertThat(p2.get("samples")).hasSize(1);
        assertThat(p2.get("samples").get(0).get("onpath_ms").asText()).isEqualTo("3.000");
        assertThat(p2.get("next_cursor").isNull()).isTrue();
    }

    @Test
    void OM_17_SH_06_reading_an_unregistered_run_is_PERMISSION_DENIED() throws Exception {
        UUID[] nr = loadedRun();
        error(list(nr[0], UUID.randomUUID(), ""), 403, "PERMISSION_DENIED");
        error(list(nr[0], nr[1], "?limit=0"), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_17_SH_06_a_cursor_past_the_long_range_is_DOMAIN_INVALID_not_a_retry() throws Exception {
        UUID[] nr = loadedRun();
        String c = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(
                "9999999999999999999_00000000-0000-0000-0000-000000000000".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        error(list(nr[0], nr[1], "?cursor=" + c), 422, "DOMAIN_INVALID");
    }

    // review #110: the keyset compared extract(epoch FROM at) expressions, so (ns, run_id, at, request_id) couldn't serve it
    @Test
    void OM_17_SH_06_the_next_page_is_an_index_range_on_the_raw_columns() throws Exception {
        UUID[] nr = loadedRun();
        try (var c = app().getConnection(); var st = c.createStatement()) {
            st.execute("SET enable_seqscan = off");
            try (var ps = c.prepareStatement("EXPLAIN " + OnPathSampleController.PAGE_AFTER)) {
                ps.setObject(1, nr[0]);
                ps.setObject(2, nr[1]);
                ps.setLong(3, 1_765_188_000_123_000L);
                ps.setObject(4, UUID.randomUUID());
                ps.setInt(5, 11);
                StringBuilder plan = new StringBuilder();
                try (var rs = ps.executeQuery()) {
                    while (rs.next()) plan.append(rs.getString(1)).append('\n');
                }
                assertThat(plan.toString()).contains("onpath_samples_run").contains("Index Cond").doesNotContain("extract");
                assertThat(plan.toString()).containsPattern("Index Cond: .*\\(ROW\\(at, request_id\\) >");
            }
        }
    }

    @Test
    void OM_17_SH_06_a_cursor_whose_id_is_not_a_uuid_is_DOMAIN_INVALID() throws Exception {
        UUID[] nr = loadedRun();
        String bad = java.util.Base64.getUrlEncoder().withoutPadding()
                .encodeToString(("1765188000123000_" + "-".repeat(36)).getBytes(java.nio.charset.StandardCharsets.UTF_8));
        MvcResult r = list(nr[0], nr[1], "?cursor=" + bad);
        assertThat(r.getResponse().getStatus()).isEqualTo(422);
    }
}
