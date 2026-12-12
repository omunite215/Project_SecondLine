package com.secondline.ledger.decisions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.LedgerDb;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/**
 * OM-14 (§9 denials are first-class, T-SEC-05): a gateway DENY of a schema-valid action (the entry carries its ADR-011
 * digest, contracts 2.11.0) becomes a DENY receipt on the run's chain, in the transaction that records the decision.
 */
class OM_14_GatewayDenyReceiptsTest {
    static final String DIGEST = "sha256:" + "d".repeat(64);

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static ObjectNode actionDeny(UUID run) {
        return OM_05_DecisionLogTest.entry(run).put("action_id", UUID.randomUUID().toString()).put("action_type", "ADJUSTMENT")
                .put("break_id", "brk_0000F001").put("action_digest", DIGEST);
    }

    static String receipts(UUID run) throws Exception {
        return query(app(), "SELECT count(*)::text FROM ledger.receipts WHERE run_id = ?", run);
    }

    @Test
    void T_SEC_05_policyDenyOfAnActionIsAReceipt() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        ObjectNode e = actionDeny(nr[1]);
        assertThat(OM_05_DecisionLogTest.send(nr[0], e).getResponse().getStatus()).isEqualTo(201);
        JsonNode r = CanonicalJson.parse(query(app(), "SELECT receipt FROM ledger.receipts WHERE run_id = ?", nr[1]));
        assertThat(SchemaRegistry.load().validate("receipts/decision_receipt.schema.json", r)).as(r.toString()).isEmpty();
        assertThat(r.get("decision").asText()).isEqualTo("DENY");
        assertThat(r.get("error_code").asText()).isEqualTo("POLICY_DENIED");
        assertThat(r.get("action_digest").asText()).isEqualTo(DIGEST);
        assertThat(r.get("policy_decision_id").asText()).isEqualTo(e.get("decision_id").asText());
        assertThat(r.get("policy_bundle_hash").asText()).isEqualTo(e.get("policy_bundle_hash").asText());
        assertThat(r.get("previous_receipt_hash").asText()).isEqualTo("GENESIS");

        assertThat(OM_05_DecisionLogTest.send(nr[0], e).getResponse().getStatus()).as("identical re-post").isEqualTo(201);
        assertThat(receipts(nr[1])).as("a re-post adds no second receipt").isEqualTo("1");
    }

    @Test
    void OM_14_noReceiptWithoutDigestForLedgerStageOrForAllow() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        OM_05_DecisionLogTest.send(nr[0], OM_05_DecisionLogTest.entry(nr[1])); // no action: a schema deny, say
        OM_05_DecisionLogTest.send(nr[0], actionDeny(nr[1]).put("stage", "ledger").put("error_code", "STATE_CONFLICT")); // executor wrote it
        OM_05_DecisionLogTest.send(nr[0], actionDeny(nr[1]).put("decision", "ALLOW").put("stage", "routed").without("error_code"));
        assertThat(receipts(nr[1])).isEqualTo("0");
    }

    /**
     * Review #100 nit 1: ONE denial-receipt rule on both sides. A gateway DENY whose code is in NO_RECEIPT (an
     * unauthenticated caller, an infrastructure failure: not a decision) is logged but chains no receipt, exactly as the
     * executor does, so a KG-12 cross-check "DENY with digest and code ∉ NO_RECEIPT ⇒ a receipt" reports no false gaps.
     */
    @Test
    void OM_14_gatewayDenyWithANoReceiptCodeIsLoggedButNotChained() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        for (String code : java.util.List.of("RETRYABLE_UNAVAILABLE", "PERMISSION_DENIED")) {
            var r = OM_05_DecisionLogTest.send(nr[0], actionDeny(nr[1]).put("error_code", code));
            assertThat(r.getResponse().getStatus()).as(code + ": " + r.getResponse().getContentAsString()).isEqualTo(201);
        }
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.policy_decisions WHERE run_id = ?", nr[1])).isEqualTo("2");
        assertThat(receipts(nr[1])).isEqualTo("0");
        assertThat(com.secondline.ledger.actions.ReceiptWriter.NO_RECEIPT)
                .containsExactlyInAnyOrder(com.secondline.contracts.generated.ErrorCode.PERMISSION_DENIED,
                        com.secondline.contracts.generated.ErrorCode.RETRYABLE_UNAVAILABLE);
    }

    /** Review F2: the receipt's issued_at is the ledger's clock, not the gateway's `at` (which stays in the log row). */
    @Test
    void OM_14_receiptTimeIsLedgerTimeNotGatewayTime() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        java.time.Instant before = java.time.Instant.now().minusSeconds(5);
        OM_05_DecisionLogTest.send(nr[0], actionDeny(nr[1]).put("at", "1970-01-01T00:00:00.000Z"));
        JsonNode r = CanonicalJson.parse(query(app(), "SELECT receipt FROM ledger.receipts WHERE run_id = ?", nr[1]));
        assertThat(java.time.Instant.parse(r.get("issued_at").asText())).isAfter(before);
        assertThat(query(app(), "SELECT to_char(at AT TIME ZONE 'UTC', 'YYYY') FROM ledger.policy_decisions WHERE run_id = ?", nr[1]))
                .isEqualTo("1970");
    }
}
