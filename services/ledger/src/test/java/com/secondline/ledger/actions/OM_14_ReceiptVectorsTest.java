package com.secondline.ledger.actions;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;

/**
 * OM-14 / SH-08 (T-SEC-05, ADR-012): the ledger's receipt hash reproduces the SH-08 chain vectors. Until now only the
 * Python generator had computed them (handoff 2026-10-30), so this is their first independent check.
 */
class OM_14_ReceiptVectorsTest {
    static JsonNode chain() throws Exception {
        return CanonicalJson.parse(Files.readString(Path.of(System.getProperty("contracts.root"), "test-vectors/receipts/chain.json")));
    }

    @Test
    void T_SEC_05_javaHashMatchesEveryChainVector() throws Exception {
        JsonNode v = chain();
        assertThat(v.get("receipts")).hasSize(5);
        String previous = "GENESIS";
        for (JsonNode entry : v.get("receipts")) {
            ObjectNode r = (ObjectNode) entry.get("receipt");
            assertThat(CanonicalJson.canonicalize(withoutExcluded(r))).isEqualTo(entry.get("canonical").asText());
            assertThat(ReceiptWriter.hash(r)).isEqualTo(r.get("receipt_hash").asText());
            assertThat(r.get("previous_receipt_hash").asText()).isEqualTo(previous);
            previous = r.get("receipt_hash").asText();
        }
    }

    @Test
    void T_SEC_05_excludeListMatchesTheSchema() throws Exception {
        JsonNode schema = CanonicalJson.parse(Files.readString(Path.of(System.getProperty("contracts.root"),
                "receipts/decision_receipt.schema.json")));
        java.util.Set<String> fromSchema = new java.util.TreeSet<>();
        schema.get("x-receipt-hash").get("exclude").forEach(n -> fromSchema.add(n.asText()));
        assertThat(new java.util.TreeSet<>(ReceiptWriter.EXCLUDE)).isEqualTo(fromSchema);
    }

    static ObjectNode withoutExcluded(ObjectNode r) {
        ObjectNode c = r.deepCopy();
        c.remove(ReceiptWriter.EXCLUDE);
        return c;
    }
}
