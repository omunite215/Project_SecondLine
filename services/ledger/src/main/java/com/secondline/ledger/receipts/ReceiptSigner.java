package com.secondline.ledger.receipts;

import com.google.crypto.tink.subtle.Ed25519Sign;
import com.google.crypto.tink.subtle.Ed25519Verify;
import com.nimbusds.jose.jwk.Curve;
import com.nimbusds.jose.jwk.JWK;
import com.nimbusds.jose.jwk.OctetKeyPair;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.Arrays;
import java.util.Base64;
import java.util.regex.Pattern;

/**
 * OM-14 / ADR-018: Ed25519 (RFC 8032) over the UTF-8 bytes of a "sha256:&lt;hex&gt;" hash string; base64url, no padding.
 * The key is an Ed25519 JWK (the project's KeyGen format, OM-14 D3) whose kid is {@code sl-receipt-<env>-v<N>}; a key
 * id containing {@code -test-} is refused unless tests switch it on. Never logs or exposes the private key.
 */
public final class ReceiptSigner {
    static final Pattern KEY_ID = Pattern.compile("^sl-receipt-[a-z0-9]+(-[a-z0-9]+)*-v[0-9]+$");
    private static final Base64.Encoder B64U = Base64.getUrlEncoder().withoutPadding();
    /**
     * Public halves of keys whose private seed is published (SH-08 part 2 vectors: sl-receipt-test-v1). Refused by key
     * material, whatever kid wraps them, unless tests switch test keys on (review F5).
     */
    private static final java.util.Set<String> PUBLISHED_TEST_KEYS = java.util.Set.of("gFfVY-M8Da002NL31BsC0ZJcow1wKOgcrNY7mTS620U");

    private final String keyId;
    private final Ed25519Sign signer;
    private final byte[] publicKey;

    private ReceiptSigner(String keyId, byte[] seed) throws GeneralSecurityException {
        this.keyId = keyId;
        this.signer = new Ed25519Sign(seed);
        this.publicKey = Ed25519Sign.KeyPair.newKeyPairFromSeed(seed).getPublicKey();
    }

    public static ReceiptSigner fromSeed(String keyId, byte[] seed, boolean allowTestKey) {
        if (keyId == null || !KEY_ID.matcher(keyId).matches()) {
            throw new IllegalStateException("receipt signing key id must look like sl-receipt-<env>-v<N>");
        }
        if (keyId.contains("-test-") && !allowTestKey) {
            throw new IllegalStateException("refusing a -test- receipt signing key outside tests (ADR-018)");
        }
        if (seed == null || seed.length != 32) throw new IllegalStateException("receipt signing key must be a 32-byte Ed25519 seed");
        try {
            ReceiptSigner s = new ReceiptSigner(keyId, seed);
            if (!allowTestKey && PUBLISHED_TEST_KEYS.contains(s.publicKeyB64url())) {
                throw new IllegalStateException("refusing the published test receipt key outside tests (ADR-018)");
            }
            return s;
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("receipt signing key unusable", e);
        } finally {
            Arrays.fill(seed, (byte) 0);
        }
    }

    /** An Ed25519 private JWK (kty OKP, crv Ed25519, d, kid). */
    public static ReceiptSigner fromJwk(String json, boolean allowTestKey) {
        JWK jwk;
        try {
            jwk = JWK.parse(json);
        } catch (java.text.ParseException e) {
            throw new IllegalStateException("receipt signing key is not a JWK");
        }
        if (!(jwk instanceof OctetKeyPair okp) || !Curve.Ed25519.equals(okp.getCurve()) || okp.getD() == null) {
            throw new IllegalStateException("receipt signing key must be a private Ed25519 JWK");
        }
        ReceiptSigner s = fromSeed(okp.getKeyID(), okp.getD().decode(), allowTestKey);
        if (okp.getX() == null || !s.publicKeyB64url().equals(okp.getX().toString())) {
            throw new IllegalStateException("receipt signing key: public x does not belong to private d");
        }
        return s;
    }

    public String keyId() {
        return keyId;
    }

    public String publicKeyB64url() {
        return B64U.encodeToString(publicKey);
    }

    public String sign(String hashString) {
        try {
            return B64U.encodeToString(signer.sign(hashString.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("receipt signing failed", e);
        }
    }

    public boolean verify(String hashString, String signature) {
        try {
            byte[] sig = Base64.getUrlDecoder().decode(signature);
            // one signature, one spelling (ADR-018 base64url, no padding): the JDK decoder accepts padding and
            // non-zero trailing bits, so a non-canonical spelling is refused here (SH-08 part 2 vectors)
            if (!B64U.encodeToString(sig).equals(signature)) return false;
            new Ed25519Verify(publicKey).verify(sig, hashString.getBytes(StandardCharsets.UTF_8));
            return true;
        } catch (GeneralSecurityException | IllegalArgumentException e) {
            return false;
        }
    }
}
