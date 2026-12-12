package com.secondline.gateway.token;

import com.nimbusds.jose.jwk.Curve;
import com.nimbusds.jose.jwk.JWK;
import com.nimbusds.jose.jwk.OctetKeyPair;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.text.ParseException;

/**
 * OM-12 (ADR-014 Addendum B): the one key the gateway's halt route trusts, the PUBLIC half of the supervisor's
 * service key, separate from the run-token and gateway-service keys. Unset, unreadable, non-Ed25519, kid-less or
 * private key material stops startup: the gateway never runs with a halt route it can't authenticate (golden rule 7).
 */
public final class SupervisorTrust {
    private final OctetKeyPair key;

    private SupervisorTrust(OctetKeyPair key) {
        this.key = key;
    }

    public static SupervisorTrust load(String path) {
        if (path == null || path.isBlank()) {
            throw new IllegalStateException("gateway.supervisor-jwk-path (GATEWAY_SUPERVISOR_JWK_PATH) is not set");
        }
        JWK jwk;
        try {
            jwk = JWK.parse(Files.readString(Path.of(path)));
        } catch (IOException | ParseException e) {
            throw new IllegalStateException("cannot read the supervisor service public key " + path, e);
        }
        if (!(jwk instanceof OctetKeyPair okp) || !Curve.Ed25519.equals(okp.getCurve())) {
            throw new IllegalStateException("the supervisor service key must be an Ed25519 OKP JWK: " + path);
        }
        if (okp.isPrivate()) {
            throw new IllegalStateException("the supervisor key file holds a private key; mount only the public half: " + path);
        }
        if (okp.getKeyID() == null || okp.getKeyID().isBlank()) {
            throw new IllegalStateException("the supervisor service key has no kid: " + path);
        }
        return new SupervisorTrust(okp);
    }

    String kid() {
        return key.getKeyID();
    }

    OctetKeyPair publicJwk() {
        return key;
    }
}
