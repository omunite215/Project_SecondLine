package com.secondline.ledger.security;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.Ed25519Verifier;
import com.nimbusds.jose.jwk.OctetKeyPair;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import java.text.ParseException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Optional;

/**
 * OM-34 (ADR-024) §11 SEC-02: verifies the supervisor service JWT for the ledger's read-only /supervisor/** realm.
 * Same discipline as the gateway's SupervisorTokens and the ledger's ServiceTokenVerifier: header (EdDSA, trusted
 * kid, typ sl-svc+jwt, no critical params) before any signature work; the trusted key only; iss/sub/aud exactly;
 * 30 s skew and at most 5 min lifetime. The audience is the ledger's own (ledger-supervisor), so the supervisor's
 * gateway halt token (aud gateway-internal) never verifies here. Any doubt is false.
 */
public final class SupervisorTokenVerifier {
    static final JOSEObjectType TYPE = new JOSEObjectType("sl-svc+jwt");
    static final String ISSUER = "secondline-supervisor";
    static final String SUBJECT = "supervisor";
    static final String AUDIENCE = "ledger-supervisor";
    static final Duration SKEW = Duration.ofSeconds(30);
    static final Duration MAX_LIFETIME = Duration.ofMinutes(5);

    private final SupervisorTrust trust;
    private final Clock clock;

    public SupervisorTokenVerifier(SupervisorTrust trust, Clock clock) {
        this.trust = trust;
        this.clock = clock;
    }

    public boolean verify(String token) {
        Optional<OctetKeyPair> key = trust.publicJwk();
        if (key.isEmpty() || token == null || token.isEmpty()) return false;
        try {
            SignedJWT jwt = SignedJWT.parse(token);
            JWSHeader h = jwt.getHeader();
            if (!JWSAlgorithm.EdDSA.equals(h.getAlgorithm()) || !key.get().getKeyID().equals(h.getKeyID()) || !TYPE.equals(h.getType())
                    || (h.getCriticalParams() != null && !h.getCriticalParams().isEmpty())) {
                return false;
            }
            if (!jwt.verify(new Ed25519Verifier(key.get()))) return false;
            JWTClaimsSet c = jwt.getJWTClaimsSet();
            if (!ISSUER.equals(c.getIssuer()) || !SUBJECT.equals(c.getSubject()) || !List.of(AUDIENCE).equals(c.getAudience())) {
                return false;
            }
            return timely(c.getIssueTime(), c.getNotBeforeTime(), c.getExpirationTime(), clock.instant());
        } catch (ParseException | JOSEException | IllegalArgumentException e) {
            return false;
        }
    }

    private static boolean timely(Date iat, Date nbf, Date exp, Instant now) {
        if (iat == null || exp == null) return false;
        if (now.isAfter(exp.toInstant().plus(SKEW))) return false;
        if (nbf != null && now.plus(SKEW).isBefore(nbf.toInstant())) return false;
        if (iat.toInstant().isAfter(now.plus(SKEW))) return false;
        return Duration.between(iat.toInstant(), exp.toInstant()).compareTo(MAX_LIFETIME) <= 0;
    }
}
