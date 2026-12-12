package com.secondline.ledger.receipts;

import static com.secondline.ledger.LedgerDb.app;
import static org.assertj.core.api.Assertions.assertThat;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.actions.OM_13_Events;
import com.secondline.ledger.actions.ReceiptWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-14 card (T-SEC-05, ADR-018 A1/A3): a REAL ledger chain + checkpoint, judged by the independent Python reference
 * verifier (scripts/signature_vectors.py, which shares no code with the ledger). Intact ⇒ ok; an edited, rehashed
 * receipt before the checkpoint ⇒ detected; a dropped tail before the checkpoint ⇒ TRUNCATED; receipts after the last
 * checkpoint ⇒ ok with the "not anchored" limitation, never "verified".
 */
class OM_14_ReferenceVerifierTest {
    static Path python;

    @BeforeAll
    static void setUp() {
        LedgerDb.migrate();
        Path venv = Path.of(System.getProperty("repo.root"), ".venv/bin/python");
        python = Files.isExecutable(venv) ? venv : null;
    }

    /** Skips locally without the repo .venv; in CI (CI set) a missing venv fails, so the cross-check can't silently vanish (review #100). */
    static void requirePython() {
        String ci = System.getenv("CI");
        if (python == null && ci != null && !ci.isBlank()) {
            throw new AssertionError("CI: the reference verifier needs .venv/bin/python with cryptography (see the java job in ci.yml)");
        }
        assumeTrue(python != null, "needs the repo .venv (make bootstrap)");
    }

    static String verdict(Path dir, ArrayNode chain, JsonNode checkpoint, String publicKey) throws Exception {
        Files.writeString(dir.resolve("chain.json"), chain.toString());
        Files.writeString(dir.resolve("cp.json"), checkpoint.toString());
        String code = "import json,sys,importlib.util;"
                + "s=importlib.util.spec_from_file_location('sv',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
                + "print(json.dumps(m.verify_checkpoint(json.load(open(sys.argv[2])),json.load(open(sys.argv[3])),{'sl-receipt-test-v1':sys.argv[4]})))";
        Process p = new ProcessBuilder(python.toString(), "-I", "-c", code,
                Path.of(System.getProperty("repo.root"), "scripts/signature_vectors.py").toString(),
                dir.resolve("chain.json").toString(), dir.resolve("cp.json").toString(), publicKey).redirectErrorStream(true).start();
        assertThat(p.waitFor(60, TimeUnit.SECONDS)).isTrue();
        String out = new String(p.getInputStream().readAllBytes(), StandardCharsets.UTF_8).trim();
        assertThat(p.exitValue()).as(out).isZero();
        JsonNode v = Contracts.MAPPER.readTree(out);
        return v.get("verdict").asText() + (v.has("limitation") ? "+limitation" : "");
    }

    static ArrayNode chain(UUID run) throws Exception {
        ArrayNode out = Contracts.MAPPER.createArrayNode();
        String all = LedgerDb.query(app(), "SELECT string_agg(receipt, E'\\n' ORDER BY seq) FROM ledger.receipts WHERE run_id = ?", run);
        for (String line : all.split("\n")) out.add(CanonicalJson.parse(line));
        return out;
    }

    @Test
    void T_SEC_05_realChainTamperingBeforeTheCheckpointIsDetected(@TempDir Path dir) throws Exception {
        requirePython();
        UUID[] nr = OM_13_Events.committed(2); // EXECUTED receipts 1, 2
        ReceiptSigner signer = OM_14_CheckpointsTest.signerUnchecked();
        ReceiptWriter w = new ReceiptWriter(JdbcClient.create(app()));
        Services.TX.executeWithoutResult(s -> w.issueDenied(nr[0], nr[1], UUID.randomUUID().toString(), "sha256:" + "e".repeat(64),
                ErrorCode.POLICY_DENIED, UUID.randomUUID(), null, Instant.now())); // DENY receipt 3
        JsonNode cp = Services.TX.execute(s -> new CheckpointWriter(JdbcClient.create(app()), signer, null).ofHead(nr[0], nr[1], Instant.now()));
        ArrayNode real = chain(nr[1]);
        String key = signer.publicKeyB64url();

        assertThat(verdict(dir, real, cp, key)).isEqualTo("ok");

        ArrayNode edited = real.deepCopy(); // A3: edit a receipt and rehash it; the link to it breaks
        ((ObjectNode) edited.get(1)).put("decision", "DENY");
        ((ObjectNode) edited.get(1)).put("receipt_hash", rehash((ObjectNode) edited.get(1)));
        assertThat(verdict(dir, edited, cp, key)).isEqualTo("LINK_BROKEN"); // receipt 3 still links to the old hash

        ArrayNode rewritten = real.deepCopy(); // A3: rewrite the whole suffix consistently; only the checkpoint catches it
        ((ObjectNode) rewritten.get(2)).put("error_code", "STATE_CONFLICT");
        ((ObjectNode) rewritten.get(2)).put("receipt_hash", rehash((ObjectNode) rewritten.get(2)));
        assertThat(verdict(dir, rewritten, cp, key)).isEqualTo("CHECKPOINT_MISMATCH");

        ArrayNode truncated = real.deepCopy();
        truncated.remove(2);
        assertThat(verdict(dir, truncated, cp, key)).isEqualTo("TRUNCATED");

        Services.TX.executeWithoutResult(s -> w.issueDenied(nr[0], nr[1], UUID.randomUUID().toString(), "sha256:" + "e".repeat(64),
                ErrorCode.POLICY_DENIED, UUID.randomUUID(), null, Instant.now())); // receipt 4, after the checkpoint
        assertThat(verdict(dir, chain(nr[1]), cp, key)).isEqualTo("ok+limitation");
    }

    static String rehash(ObjectNode r) {
        ObjectNode c = r.deepCopy();
        c.remove(java.util.List.of("receipt_hash", "signature", "signature_key_id"));
        return com.secondline.contracts.Digests.sha256Canonical(c);
    }
}
