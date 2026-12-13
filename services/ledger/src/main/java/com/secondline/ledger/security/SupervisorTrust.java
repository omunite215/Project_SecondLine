package com.secondline.ledger.security;

import com.nimbusds.jose.jwk.Curve;
import com.nimbusds.jose.jwk.JWK;
import com.nimbusds.jose.jwk.OctetKeyPair;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.text.ParseException;
import java.util.Optional;

/**
 * OM-34 (ADR-024): the PUBLIC half of the supervisor service key, the only key the /supervisor/** realm trusts. Unlike
 * the gateway key it is optional: the supervisor isn't part of every stack (controls=off), so an unset path means
 * the realm trusts nothing (every call 403) while the ledger still starts. A key that IS configured but unreadable,
 * non-Ed25519, kid-less or private is a startup failure (golden rule 7).
 */
public final class SupervisorTrust {
    private final OctetKeyPair key; // null = not configured

    private SupervisorTrust(OctetKeyPair key) {
        this.key = key;
    }

    public static SupervisorTrust load(String path) {
        if (path == null || path.isBlank()) return new SupervisorTrust(null);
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
            throw new IllegalStateException("the supervisor service key file holds a private key; mount only the public half: " + path);
        }
        if (okp.getKeyID() == null || okp.getKeyID().isBlank()) {
            throw new IllegalStateException("the supervisor service key has no kid: " + path);
        }
        return new SupervisorTrust(okp);
    }

    Optional<OctetKeyPair> publicJwk() {
        return Optional.ofNullable(key);
    }
}
