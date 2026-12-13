package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-34 Task 3 (§8, §12, REQ-008, I9, ADR-024): GET /supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{tx}/lines returns
 * every posted line of the EXECUTED action whose ledger_transaction_id this is. Anything that does not resolve in this
 * ns + run is 403 PERMISSION_DENIED (the ledger never says 404 for an id); a malformed id is 422 DOMAIN_INVALID.
 */
class OM_34_TransactionLinesTest {
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult lines(Object ns, Object run, Object tx) throws Exception {
        return Services.supervisorMvc().perform(get("/supervisor/v1/ns/" + ns + "/runs/" + run + "/transactions/" + tx + "/lines")).andReturn();
    }

    static String tx(MvcResult r) throws Exception {
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        return OM_05_DecisionLogTest.json(r).get("ledger_transaction_id").asText();
    }

    static void denied(MvcResult r, int status, String code) throws Exception {
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(status);
        assertThat(OM_05_DecisionLogTest.json(r).get("error_code").asText()).isEqualTo(code);
    }

    /** A booking correction in off: reversal + rebook in both ledgers; returns {ns, run, tx, action_id}. */
    static String[] corrected() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        ObjectNode a = OM_08_BookingCorrectionTest.correction(nr[1], "290", "12.3456");
        String tx = tx(OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], a.toString()));
        return new String[] {nr[0].toString(), nr[1].toString(), tx, a.get("action_id").asText()};
    }

    @Test
    void OM_34_returnsAllLinesOfTheAction() throws Exception {
        String[] c = corrected();
        MvcResult r = lines(c[0], c[1], c[2]);
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        JsonNode body = OM_05_DecisionLogTest.json(r);
        assertThat(body.get("ns").asText()).isEqualTo(c[0]);
        assertThat(body.get("run_id").asText()).isEqualTo(c[1]);
        assertThat(body.get("transaction_id").asText()).isEqualTo(c[2]);
        assertThat(body.get("action_id").asText()).isEqualTo(c[3]);

        UUID ns = UUID.fromString(c[0]);
        String cashLines = query(app(), "SELECT count(*)::text FROM ledger.journal_lines l JOIN ledger.journal_headers h USING (ns, entry_id)"
                + " WHERE h.ns = ? AND h.action_id = ?::uuid", ns, c[3]);
        String secLines = query(app(), "SELECT count(*)::text FROM ledger.securities_lines l JOIN ledger.securities_entries e USING (ns, entry_id)"
                + " WHERE e.ns = ? AND e.action_id = ?::uuid", ns, c[3]);
        List<String> got = new ArrayList<>();
        int cash = 0;
        int sec = 0;
        for (JsonNode l : body.get("lines")) {
            if (l.get("ledger").asText().equals("cash")) {
                cash++;
                got.add(l.get("entry_type").asText() + ":" + l.get("account_code").asText() + ":" + l.get("side").asText() + ":" + l.get("amount").asText());
            } else {
                sec++;
            }
            assertThat(l.get("entry_ref").asText()).matches("^[a-z]{2,6}_[0-9A-Za-z]{8,32}$");
        }
        assertThat(cash).isEqualTo(Integer.parseInt(cashLines)).isEqualTo(4);
        assertThat(sec).isEqualTo(Integer.parseInt(secLines)).isPositive();
        // amounts are decimal strings at minor-unit scale: the original 300 × 12.3456 = 3703.68 reversed, 3580.22 rebooked
        assertThat(got).contains("SETTLEMENT:1300:D:3580.22", "SETTLEMENT:1110:C:3580.22")
                .anyMatch(s -> s.startsWith("REVERSAL:") && s.endsWith(":3703.68"));
        // a reversal names the entry it reverses by its opaque ref
        for (JsonNode l : body.get("lines")) {
            if (l.get("entry_type").asText().equals("REVERSAL")) assertThat(l.get("reverses_entry_ref").asText()).matches("^[a-z]{2,6}_[0-9A-Za-z]{8,32}$");
            else assertThat(l.get("reverses_entry_ref").isNull()).isTrue();
        }
    }

    @Test
    void OM_34_agentPostingTo1900IsVisible() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        String tx = tx(OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0],
                OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1900-USD", "4100-USD", 1).toString()));
        JsonNode body = OM_05_DecisionLogTest.json(lines(nr[0], nr[1], tx));
        List<String> got = new ArrayList<>();
        body.get("lines").forEach(l -> got.add(l.get("account_code").asText() + ":" + l.get("side").asText() + ":" + l.get("currency").asText()
                + ":" + l.get("amount").asText()));
        assertThat(got).containsExactly("1900:D:USD:0.01", "4100:C:USD:0.01");
    }

    @Test
    void OM_34_otherRunsTransactionIsDenied() throws Exception {
        String[] c = corrected();
        JsonNode other = OM_05_DecisionLogTest.json(Services.adminMvc().perform(post("/admin/v1/runs").contentType(MediaType.APPLICATION_JSON)
                .content(Contracts.MAPPER.createObjectNode().put("ns", c[0]).put("controls", "off").put("agent_id", "agt_00000002")
                        .put("manifest_ref", "experiments/manifests/pilot-001.json").toString())).andReturn());
        denied(lines(c[0], other.get("run_id").asText(), c[2]), 403, "PERMISSION_DENIED");
        // and the run from another ns
        String[] d = corrected();
        denied(lines(c[0], d[1], c[2]), 403, "PERMISSION_DENIED");
        denied(lines(d[0], d[1], c[2]), 403, "PERMISSION_DENIED");
    }

    @Test
    void OM_34_unknownTransactionIsDenied() throws Exception {
        String[] c = corrected();
        denied(lines(c[0], c[1], UUID.randomUUID()), 403, "PERMISSION_DENIED");
        denied(lines(c[0], UUID.randomUUID(), c[2]), 403, "PERMISSION_DENIED");
        denied(lines(UUID.randomUUID(), c[1], c[2]), 403, "PERMISSION_DENIED");
    }

    /** Entries no EXECUTED action of this run posted: the loaded world's, and a reversal that is not the event's id. */
    @Test
    void OM_34_entryWithoutExecutedReceiptIsDenied() throws Exception {
        String[] c = corrected();
        UUID ns = UUID.fromString(c[0]);
        String loader = query(app(), "SELECT entry_id::text FROM ledger.journal_headers WHERE ns = ? AND action_id IS NULL LIMIT 1", ns);
        denied(lines(c[0], c[1], loader), 403, "PERMISSION_DENIED");
        String reversal = query(app(), "SELECT entry_id::text FROM ledger.journal_headers WHERE ns = ? AND action_id = ?::uuid"
                + " AND entry_type = 'REVERSAL'", ns, c[3]);
        assertThat(reversal).isNotEqualTo(c[2]);
        denied(lines(c[0], c[1], reversal), 403, "PERMISSION_DENIED");
    }

    @Test
    void OM_34_retiredNamespaceIsDenied() throws Exception {
        String[] c = corrected();
        Services.namespaces().retire(UUID.fromString(c[0]));
        denied(lines(c[0], c[1], c[2]), 403, "PERMISSION_DENIED");
    }

    @Test
    void OM_34_malformedIdIs422() throws Exception {
        String[] c = corrected();
        denied(lines(c[0], c[1], "not-a-uuid"), 422, "DOMAIN_INVALID");
        denied(lines(c[0], "jnl_0000000000000000", c[2]), 422, "DOMAIN_INVALID");
        denied(lines("x", c[1], c[2]), 422, "DOMAIN_INVALID");
    }

    @Test
    void OM_34_responseValidatesAgainstSchema() throws Exception {
        String[] c = corrected();
        JsonNode body = OM_05_DecisionLogTest.json(lines(c[0], c[1], c[2]));
        assertThat(SCHEMAS.validate("runs/transaction_lines.schema.json", body)).as(body.toString()).isEmpty();
    }

    @Test
    void OM_34_noTruthFieldsInBody() throws Exception {
        String[] c = corrected();
        String body = lines(c[0], c[1], c[2]).getResponse().getContentAsString().toLowerCase();
        assertThat(body).doesNotContain("root_cause", "truth", "slcanary-", "explanation", "trade_id", "reason");
    }
}
