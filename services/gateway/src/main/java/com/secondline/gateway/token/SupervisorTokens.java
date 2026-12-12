package com.secondline.gateway.token;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.Ed25519Verifier;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import java.text.ParseException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.List;

/**
 * OM-12: verifies the supervisor's service JWT for the gateway-internal halt route, in the ledger's order (OM-07):
 * header (EdDSA, trusted kid, typ sl-svc+jwt, no critical params) before any signature work; the signature with the
 * trusted key only; iss/sub/aud exactly; 30 s skew and at most 5 min lifetime. Any doubt is false.
 */
public final class SupervisorTokens {
    static final JOSEObjectType TYPE = new JOSEObjectType("sl-svc+jwt");
    static final String ISSUER = "secondline-supervisor";
    static final String SUBJECT = "supervisor";
    static final String AUDIENCE = "gateway-internal";
    static final Duration SKEW = Duration.ofSeconds(30);
    static final Duration MAX_LIFETIME = Duration.ofMinutes(5);

    private final SupervisorTrust trust;
    private final Clock clock;

    public SupervisorTokens(SupervisorTrust trust, Clock clock) {
        this.trust = trust;
        this.clock = clock;
    }

    public boolean verify(String token) {
        if (token == null || token.isEmpty()) return false;
        try {
            SignedJWT jwt = SignedJWT.parse(token);
            JWSHeader h = jwt.getHeader();
            if (!JWSAlgorithm.EdDSA.equals(h.getAlgorithm()) || !trust.kid().equals(h.getKeyID()) || !TYPE.equals(h.getType())
                    || (h.getCriticalParams() != null && !h.getCriticalParams().isEmpty())) {
                return false;
            }
            if (!jwt.verify(new Ed25519Verifier(trust.publicJwk()))) return false;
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
