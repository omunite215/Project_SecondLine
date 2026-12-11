package com.secondline.ledger.receipts;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerAuth;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.actions.OM_13_Events;
import com.secondline.ledger.actions.ReceiptWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-14 (ADR-018, T-SEC-05): signed checkpoints of a run's chain, every N receipts in the commit transaction and on
 * demand; per-receipt signatures when switched on; the signing key is mandatory and test keys are refused by default.
 */
class OM_14_CheckpointsTest {
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static ReceiptSigner signer() throws Exception {
        return ReceiptSigner.fromJwk(Files.readString(Path.of(LedgerAuth.receiptKeyPath())), true);
    }

    static UUID[] run() throws Exception {
        return OM_13_Events.committed(1); // a loaded run in off mode with one EXECUTED receipt
    }

    static void deny(ReceiptWriter w, UUID[] nr, int n) {
        for (int i = 0; i < n; i++) {
            Services.TX.executeWithoutResult(s -> w.issueDenied(nr[0], nr[1], UUID.randomUUID().toString(), "sha256:" + "e".repeat(64),
                    ErrorCode.POLICY_DENIED, UUID.randomUUID(), null, Instant.now()));
        }
    }

    @Test
    void T_SEC_05_everyNthReceiptIsCheckpointedSignedAndAnchored(@TempDir Path anchors) throws Exception {
        UUID[] nr = run();
        JdbcClient jdbc = JdbcClient.create(app());
        CheckpointWriter cw = new CheckpointWriter(jdbc, signer(), anchors);
        ReceiptWriter w = new ReceiptWriter(jdbc, new ReceiptPolicy(signer(), true, 2, cw));
        deny(w, nr, 3); // receipts 2, 3, 4 → checkpoints at 2 and 4

        assertThat(query(app(), "SELECT string_agg(count::text, ',' ORDER BY count) FROM ledger.receipt_checkpoints WHERE run_id = ?", nr[1]))
                .isEqualTo("2,4");
        JsonNode cp = CanonicalJson.parse(query(app(), "SELECT checkpoint FROM ledger.receipt_checkpoints WHERE run_id = ? AND count = 4", nr[1]));
        assertThat(SCHEMAS.validate("receipts/checkpoint.schema.json", cp)).as(cp.toString()).isEmpty();
        assertThat(cp.get("chain_scope").asText()).isEqualTo(nr[1].toString());
        assertThat(cp.get("last_receipt_hash").asText())
                .isEqualTo(query(app(), "SELECT receipt_hash FROM ledger.receipts WHERE run_id = ? AND seq = 4", nr[1]));
        assertThat(signer().verify(Checkpoints.hash((ObjectNode) cp), cp.get("signature").asText())).isTrue();
        assertThat(Files.readString(anchors.resolve(nr[1] + "/4.json")).trim()).isEqualTo(CanonicalJson.canonicalize(cp));

        // sign-each: the signature covers receipt_hash and stays outside it
        JsonNode r = CanonicalJson.parse(query(app(), "SELECT receipt FROM ledger.receipts WHERE run_id = ? AND seq = 3", nr[1]));
        assertThat(r.get("signature_key_id").asText()).isEqualTo("sl-receipt-test-v1");
        assertThat(signer().verify(r.get("receipt_hash").asText(), r.get("signature").asText())).isTrue();
        assertThat(SCHEMAS.validate("receipts/decision_receipt.schema.json", r)).isEmpty();
    }

    @Test
    void OM_14_runEndCheckpointIsTheHeadAndIdempotent(@TempDir Path anchors) throws Exception {
        UUID[] nr = run();
        CheckpointWriter cw = new CheckpointWriter(JdbcClient.create(app()), signer(), anchors);
        JsonNode first = Services.TX.execute(s -> cw.ofHead(nr[0], nr[1], Instant.now()));
        JsonNode again = Services.TX.execute(s -> cw.ofHead(nr[0], nr[1], Instant.now().plusSeconds(5)));
        assertThat(again).isEqualTo(first);
        assertThat(first.get("count").asInt()).isEqualTo(1);
    }

    @Test
    void OM_14_noReceiptsNothingToCheckpoint() throws Exception {
        UUID[] nr = com.secondline.ledger.decisions.OM_05_DecisionLogTest.loadedRun();
        CheckpointWriter cw = new CheckpointWriter(JdbcClient.create(app()), signer(), null);
        assertThatThrownBy(() -> Services.TX.execute(s -> cw.ofHead(nr[0], nr[1], Instant.now()))).hasMessageContaining("no receipts");
    }

    /** The FK binds a checkpoint to the exact receipt (seq and hash): it can't name another head. Immutable. */
    @Test
    void OM_14_checkpointRowsBindTheirReceiptAndAreImmutable() throws Exception {
        UUID[] nr = run();
        String good = query(app(), "SELECT receipt_hash FROM ledger.receipts WHERE run_id = ? AND seq = 1", nr[1]);
        assertThatThrownBy(() -> exec(app(), "INSERT INTO ledger.receipt_checkpoints (ns, run_id, count, last_receipt_hash, signature_key_id,"
                + " checkpoint, issued_at) VALUES (?, ?, 1, ?, 'sl-receipt-test-v1', '{}', now())", nr[0], nr[1], "sha256:" + "0".repeat(64)))
                .hasMessageContaining("foreign key");
        Services.TX.execute(s -> new CheckpointWriter(JdbcClient.create(app()), OM_14_CheckpointsTest.signerUnchecked(), null)
                .at(nr[0], nr[1], 1, good, Instant.now()));
        assertThatThrownBy(() -> exec(superuser(), "UPDATE ledger.receipt_checkpoints SET count = count WHERE run_id = ?", nr[1]))
                .hasMessageContaining("immutable");
        assertThatThrownBy(() -> exec(app(), "DELETE FROM ledger.receipt_checkpoints WHERE run_id = ?", nr[1]))
                .hasMessageContaining("permission denied");
    }

    static ReceiptSigner signerUnchecked() {
        try {
            return signer();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    /** ADR-018 / D3: no key = no start; a test key is refused unless switched on. */
    @Test
    void OM_14_signingKeyIsMandatoryAndTestKeysAreOptIn() {
        assertThatThrownBy(() -> new ReceiptsConfig().receiptSigner("", false)).hasMessageContaining("SL_RECEIPT_SIGNING_JWK_PATH");
        assertThatThrownBy(() -> new ReceiptsConfig().receiptSigner(LedgerAuth.receiptKeyPath(), false)).hasMessageContaining("-test-");
        assertThat(new ReceiptsConfig().receiptSigner(LedgerAuth.receiptKeyPath(), true).keyId()).isEqualTo("sl-receipt-test-v1");
    }
}
