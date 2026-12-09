package com.secondline.ledger.receipts;

import static com.secondline.ledger.LedgerDb.app;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.actions.ReceiptWriter;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-14 review #100 (ADR-018, T-SEC-05, KG-12): the contracted export of a run's receipt chain and checkpoints, so an
 * independent verifier reads a real run without SQL. Pages concatenated = the stored chain, from GENESIS, in seq order.
 */
class OM_14_ReceiptExportTest {
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult call(MockMvc mvc, String path) throws Exception {
        return mvc.perform(get(path)).andReturn();
    }

    static JsonNode json(MvcResult r) throws Exception {
        return CanonicalJson.parse(r.getResponse().getContentAsString());
    }

    static String code(MvcResult r) throws Exception {
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isBetween(400, 499);
        return json(r).get("error_code").asText();
    }

    static List<String> storedChain(UUID run) {
        return JdbcClient.create(app()).sql("SELECT receipt FROM ledger.receipts WHERE run_id = ? ORDER BY seq").param(run)
                .query(String.class).list();
    }

    static String receipts(UUID[] nr) {
        return "/admin/v1/ns/" + nr[0] + "/runs/" + nr[1] + "/receipts";
    }

    @Test
    void T_SEC_05_pagesConcatenateToTheStoredChainFromGenesis() throws Exception {
        UUID[] nr = OM_14_CheckpointsTest.run();
        OM_14_CheckpointsTest.deny(new ReceiptWriter(JdbcClient.create(app())), nr, 6); // 7 receipts
        MockMvc mvc = Services.receiptsMvc();

        List<String> got = new ArrayList<>();
        List<JsonNode> cursors = new ArrayList<>();
        String next = receipts(nr) + "?limit=3";
        while (true) {
            MvcResult r = call(mvc, next);
            assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
            JsonNode page = json(r);
            assertThat(SCHEMAS.validate("receipts/receipt_page.schema.json", page)).as(page.toString()).isEmpty();
            assertThat(page.get("run_id").asText()).isEqualTo(nr[1].toString());
            page.get("items").forEach(i -> got.add(CanonicalJson.canonicalize(i)));
            cursors.add(page.get("next_after_seq"));
            if (page.get("next_after_seq").isNull()) break;
            next = receipts(nr) + "?limit=3&after_seq=" + page.get("next_after_seq").asInt();
        }
        assertThat(got).isEqualTo(storedChain(nr[1]));
        assertThat(cursors.toString()).isEqualTo("[3, 6, null]");
        assertThat(CanonicalJson.parse(got.get(0)).get("previous_receipt_hash").asText()).isEqualTo("GENESIS");
    }

    @Test
    void T_SEC_05_aPageThatEndsTheChainSaysSoAndTheDefaultLimitIs200() throws Exception {
        UUID[] nr = OM_14_CheckpointsTest.run();
        OM_14_CheckpointsTest.deny(new ReceiptWriter(JdbcClient.create(app())), nr, 2); // 3 receipts
        MockMvc mvc = Services.receiptsMvc();

        JsonNode exact = json(call(mvc, receipts(nr) + "?limit=3"));
        assertThat(exact.get("items")).hasSize(3);
        assertThat(exact.get("next_after_seq").isNull()).isTrue(); // no empty trailing page
        JsonNode all = json(call(mvc, receipts(nr)));
        assertThat(all.get("items")).hasSize(3);
        JsonNode past = json(call(mvc, receipts(nr) + "?after_seq=3"));
        assertThat(past.get("items")).isEmpty();
        assertThat(past.get("next_after_seq").isNull()).isTrue();
        assertThat(SCHEMAS.validate("receipts/receipt_page.schema.json", past)).isEmpty();
    }

    @Test
    void T_SEC_05_badParametersAreDomainInvalid() throws Exception {
        UUID[] nr = OM_14_CheckpointsTest.run();
        MockMvc mvc = Services.receiptsMvc();
        for (String q : List.of("?limit=0", "?limit=501", "?limit=x", "?limit=", "?after_seq=-1", "?after_seq=x", "?after_seq=1.5",
                "?after_seq=99999999999")) {
            assertThat(code(call(mvc, receipts(nr) + q))).as(q).isEqualTo("DOMAIN_INVALID");
        }
        assertThat(code(call(mvc, "/admin/v1/ns/" + nr[0] + "/runs/not-a-uuid/receipts"))).isEqualTo("DOMAIN_INVALID");
        assertThat(code(call(mvc, "/admin/v1/ns/" + nr[0] + "/runs/not-a-uuid/checkpoints"))).isEqualTo("DOMAIN_INVALID");
    }

    @Test
    void T_SEC_05_aRunNotRegisteredInThisNamespaceIsRefused() throws Exception {
        UUID[] nr = OM_14_CheckpointsTest.run();
        UUID[] other = OM_14_CheckpointsTest.run();
        MockMvc mvc = Services.receiptsMvc();
        String unknown = "/admin/v1/ns/" + nr[0] + "/runs/" + UUID.randomUUID();
        String foreign = "/admin/v1/ns/" + nr[0] + "/runs/" + other[1]; // another namespace's run
        for (String p : List.of(unknown + "/receipts", unknown + "/checkpoints", foreign + "/receipts", foreign + "/checkpoints")) {
            MvcResult r = call(mvc, p);
            assertThat(r.getResponse().getStatus()).as(p).isEqualTo(403);
            assertThat(code(r)).isEqualTo("PERMISSION_DENIED");
        }
    }

    @Test
    void T_SEC_05_checkpointsAreListedInCountOrder(@TempDir Path anchors) throws Exception {
        UUID[] nr = OM_14_CheckpointsTest.run();
        MockMvc mvc = Services.receiptsMvc();
        JsonNode none = json(call(mvc, "/admin/v1/ns/" + nr[0] + "/runs/" + nr[1] + "/checkpoints"));
        assertThat(none.get("items")).isEmpty();
        assertThat(SCHEMAS.validate("receipts/checkpoint_list.schema.json", none)).isEmpty();

        JdbcClient jdbc = JdbcClient.create(app());
        CheckpointWriter cw = new CheckpointWriter(jdbc, OM_14_CheckpointsTest.signer(), anchors);
        OM_14_CheckpointsTest.deny(new ReceiptWriter(jdbc, new ReceiptPolicy(OM_14_CheckpointsTest.signer(), false, 2, cw)), nr, 3);

        JsonNode list = json(call(mvc, "/admin/v1/ns/" + nr[0] + "/runs/" + nr[1] + "/checkpoints"));
        assertThat(SCHEMAS.validate("receipts/checkpoint_list.schema.json", list)).as(list.toString()).isEmpty();
        assertThat(list.get("run_id").asText()).isEqualTo(nr[1].toString());
        List<String> got = new ArrayList<>();
        list.get("items").forEach(i -> got.add(CanonicalJson.canonicalize(i)));
        assertThat(got).isEqualTo(jdbc.sql("SELECT checkpoint FROM ledger.receipt_checkpoints WHERE run_id = ? ORDER BY count")
                .param(nr[1]).query(String.class).list());
        assertThat(got).hasSize(2);
    }
}
