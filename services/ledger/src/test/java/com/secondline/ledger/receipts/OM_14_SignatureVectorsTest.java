package com.secondline.ledger.receipts;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import org.junit.jupiter.api.Test;

/**
 * OM-14 / SH-08 part 2 (ADR-018, T-SEC-05): the Java signer reproduces the Python vectors byte for byte (Ed25519 is
 * deterministic), so the two implementations agree on every signature and on the checkpoint hash.
 */
class OM_14_SignatureVectorsTest {
    static JsonNode vectors() throws Exception {
        return CanonicalJson.parse(Files.readString(Path.of(System.getProperty("contracts.root"), "test-vectors/receipts/signatures.json")));
    }

    static ReceiptSigner testSigner() throws Exception {
        JsonNode k = vectors().get("test_key");
        return ReceiptSigner.fromSeed(k.get("public_jwk").get("kid").asText(),
                Base64.getUrlDecoder().decode(k.get("private_seed_b64url").asText()), true);
    }

    @Test
    void T_SEC_05_javaSignaturesMatchTheVectors() throws Exception {
        ReceiptSigner s = testSigner();
        assertThat(s.publicKeyB64url()).isEqualTo(vectors().get("test_key").get("public_jwk").get("x").asText());
        for (JsonNode r : vectors().get("receipt_signatures")) {
            assertThat(s.sign(r.get("receipt_hash").asText())).isEqualTo(r.get("signature").asText());
            assertThat(s.verify(r.get("receipt_hash").asText(), r.get("signature").asText())).isTrue();
        }
    }

    @Test
    void T_SEC_05_javaCheckpointHashAndSignatureMatchTheVectors() throws Exception {
        JsonNode v = vectors().get("checkpoint");
        ObjectNode cp = (ObjectNode) v.get("checkpoint").deepCopy();
        String signature = cp.remove("signature").asText();
        assertThat(Checkpoints.hash(cp)).isEqualTo(v.get("checkpoint_hash").asText());
        assertThat(testSigner().sign(Checkpoints.hash(cp))).isEqualTo(signature);
    }

    /** SH-08 part 2: per-receipt tamper vectors, incl. the encodings a lenient base64url decoder would accept. */
    @Test
    void T_SEC_05_javaAgreesWithEveryReceiptSignatureTamperVerdict() throws Exception {
        ReceiptSigner s = testSigner();
        int n = 0;
        for (JsonNode t : vectors().get("receipt_signature_tamper")) {
            String expect = t.get("expect").asText(), name = t.get("name").asText();
            if (expect.equals("UNKNOWN_KEY")) { // resolved from the pinned key list before any signature check
                assertThat(t.get("signature_key_id").asText()).as(name).isNotEqualTo(s.keyId());
            } else {
                assertThat(s.verify(t.get("receipt_hash").asText(), t.get("signature").asText())).as(name).isEqualTo(expect.equals("ok"));
            }
            n++;
        }
        assertThat(n).isEqualTo(9);
    }

    @Test
    void OM_14_aForgedSignatureDoesNotVerify() throws Exception {
        ReceiptSigner s = testSigner();
        String hash = vectors().get("receipt_signatures").get(0).get("receipt_hash").asText();
        String sig = s.sign(hash);
        String forged = (sig.charAt(0) == 'A' ? "B" : "A") + sig.substring(1);
        assertThat(s.verify(hash, forged)).isFalse();
        assertThat(s.verify(hash.replace('a', 'b'), sig)).isFalse();
    }

    /** ADR-018: a test key id is refused unless the test switch is on; ids follow sl-receipt-<env>-v<N>. */
    @Test
    void OM_14_testKeysAndBadKeyIdsAreRefused() throws Exception {
        byte[] seed = new byte[32];
        assertThatThrownBy(() -> ReceiptSigner.fromSeed("sl-receipt-test-v1", seed, false)).hasMessageContaining("test");
        assertThatThrownBy(() -> ReceiptSigner.fromSeed("gw-1234", seed, false)).hasMessageContaining("key id");
        assertThat(ReceiptSigner.fromSeed("sl-receipt-local-v1", seed, false).keyId()).isEqualTo("sl-receipt-local-v1");
    }

    /** Review F5: the public test seed is refused by its key material, whatever kid it is wrapped in. */
    @Test
    void OM_14_publicTestSeedIsRefusedUnderAnyKid() throws Exception {
        byte[] seed = Base64.getUrlDecoder().decode(vectors().get("test_key").get("private_seed_b64url").asText());
        assertThatThrownBy(() -> ReceiptSigner.fromSeed("sl-receipt-local-v1", seed.clone(), false)).hasMessageContaining("test");
        assertThat(ReceiptSigner.fromSeed("sl-receipt-local-v1", seed.clone(), true).keyId()).isEqualTo("sl-receipt-local-v1");
    }

    /** Review F5: a JWK whose public x does not belong to its private d is refused (the pinned .pub.jwk would lie). */
    @Test
    void OM_14_jwkWithMismatchedPublicHalfIsRefused() throws Exception {
        String d = Base64.getUrlEncoder().withoutPadding().encodeToString(new byte[32]);
        String x = vectors().get("test_key").get("public_jwk").get("x").asText();
        String jwk = "{\"kty\":\"OKP\",\"crv\":\"Ed25519\",\"kid\":\"sl-receipt-local-v1\",\"d\":\"" + d + "\",\"x\":\"" + x + "\"}";
        assertThatThrownBy(() -> ReceiptSigner.fromJwk(jwk, false)).hasMessageContaining("public");
    }
}
