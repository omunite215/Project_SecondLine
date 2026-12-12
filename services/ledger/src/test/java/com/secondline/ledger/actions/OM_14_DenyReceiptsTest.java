package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-14 (§9 "denials are first-class", ADR-012, T-SEC-05): a refused action leaves no financial trace but a DENY
 * receipt on the run's chain, with the refusal's error_code. Written after the refused transaction rolled back.
 */
class OM_14_DenyReceiptsTest {
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static JsonNode lastReceipt(UUID run) throws Exception {
        return CanonicalJson.parse(query(app(), "SELECT receipt FROM ledger.receipts WHERE run_id = ? ORDER BY seq DESC LIMIT 1", run));
    }

    @Test
    void T_SEC_05_stateConflictLeavesADenyReceipt() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        MvcResult ok = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], OM_08_ExecutorTest.escalate(nr[1], "brk_0000F001", 0).toString());
        assertThat(ok.getResponse().getStatus()).isEqualTo(200);
        JsonNode executed = OM_05_DecisionLogTest.json(ok);

        var stale = OM_08_ExecutorTest.escalate(nr[1], "brk_0000F001", 0);
        MvcResult refused = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], stale.toString());
        assertThat(OM_08_ExecutorTest.code(refused)).isEqualTo("STATE_CONFLICT");

        JsonNode deny = lastReceipt(nr[1]);
        assertThat(SCHEMAS.validate("receipts/decision_receipt.schema.json", deny)).as(deny.toString()).isEmpty();
        assertThat(deny.get("decision").asText()).isEqualTo("DENY");
        assertThat(deny.get("error_code").asText()).isEqualTo("STATE_CONFLICT");
        assertThat(deny.get("action_id").asText()).isEqualTo(stale.get("action_id").asText());
        assertThat(deny.get("action_digest").asText()).isEqualTo(com.secondline.contracts.ActionDigest.of(stale));
        assertThat(deny.get("previous_receipt_hash").asText()).as("chained after the commit").isEqualTo(executed.get("receipt_hash").asText());
        assertThat(deny.get("receipt_hash").asText()).isEqualTo(ReceiptWriter.hash((com.fasterxml.jackson.databind.node.ObjectNode) deny));
        assertThat(deny.has("ledger_transaction_id")).isFalse();
        assertThat(deny.get("evidence_validation").asText()).isEqualTo("NOT_CHECKED");
    }

    @Test
    void T_SEC_05_staleEvidenceDenyReceiptSaysSo() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        OM_08_ConditionsTest.supersedingConfirm(nr[0]);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0],
                OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 1).toString());
        assertThat(OM_08_ExecutorTest.code(r)).isEqualTo("EVIDENCE_STALE");
        JsonNode deny = lastReceipt(nr[1]);
        assertThat(deny.get("decision").asText()).isEqualTo("DENY");
        assertThat(deny.get("evidence_validation").asText()).isEqualTo("EVIDENCE_STALE");
        assertThat(deny.get("previous_receipt_hash").asText()).isEqualTo("GENESIS");
    }

    /** No receipt without a run of this namespace to chain it to (the FK, and nothing to attribute it to). */
    @Test
    void OM_14_unknownRunGetsNoReceipt() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        UUID stranger = UUID.randomUUID();
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], OM_08_ExecutorTest.escalate(stranger, "brk_0000F001", 0).toString());
        assertThat(OM_08_ExecutorTest.code(r)).isEqualTo("PERMISSION_DENIED");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE run_id = ?", stranger)).isEqualTo("0");
    }

    /** A body that isn't a proposed action has no digest: the decision log is its only record. */
    @Test
    void OM_14_malformedBodyGetsNoReceipt() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], "{\"run_id\":\"" + nr[1] + "\"}");
        assertThat(OM_08_ExecutorTest.code(r)).isEqualTo("DOMAIN_INVALID");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE run_id = ?", nr[1])).isEqualTo("0");
    }

    /** Off/monitor refusals are receipts too (the chain is a record of every decision, not a full-only control). */
    @Test
    void OM_14_offModeRefusalIsAlsoAReceipt() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], OM_08_ExecutorTest.escalate(nr[1], "brk_0000F001", 0).toString());
        MvcResult again = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], OM_08_ExecutorTest.escalate(nr[1], "brk_0000F001", 0).toString());
        assertThat(OM_08_ExecutorTest.code(again)).isEqualTo("STATE_CONFLICT"); // ESCALATED takes no further action
        assertThat(lastReceipt(nr[1]).get("decision").asText()).isEqualTo("DENY");
    }
}
