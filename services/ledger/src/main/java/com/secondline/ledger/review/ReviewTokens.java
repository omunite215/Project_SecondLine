package com.secondline.ledger.review;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.Ed25519Signer;
import com.nimbusds.jose.crypto.Ed25519Verifier;
import com.nimbusds.jose.jwk.Curve;
import com.nimbusds.jose.jwk.OctetKeyPair;
import com.nimbusds.jose.jwk.gen.OctetKeyPairGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import java.text.ParseException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

/**
 * OM-20 / ADR-022: reviewer tokens. EdDSA with a key generated at start and never stored (a restart logs everyone
 * out); typ sl-review+jwt, iss ledger, aud review, sub = user id, role, life 1 h, 30 s skew. Verification also
 * re-reads the user list, so a removed user's token stops working, and the role comes from the list, not the token.
 */
public final class ReviewTokens {
    static final JOSEObjectType TYPE = new JOSEObjectType("sl-review+jwt");
    static final Duration LIFETIME = Duration.ofHours(1);
    static final Duration SKEW = Duration.ofSeconds(30);

    public record Issued(String token, Instant expiresAt) {}

    /** A verified reviewer and the token's expiry (an SSE stream ends there). */
    public record Verified(ReviewUsers.User user, Instant expiresAt) {}

    private final OctetKeyPair key;
    private final ReviewUsers users;
    private final Clock clock;

    public ReviewTokens(ReviewUsers users, Clock clock) {
        try {
            this.key = new OctetKeyPairGenerator(Curve.Ed25519).keyID("sl-review-" + UUID.randomUUID()).generate();
        } catch (JOSEException e) {
            throw new IllegalStateException("review signing key", e);
        }
        this.users = users;
        this.clock = clock;
    }

    public Issued issue(ReviewUsers.User u) {
        Instant now = clock.instant();
        Instant exp = now.plus(LIFETIME);
        JWTClaimsSet claims = new JWTClaimsSet.Builder().issuer("ledger").audience("review").subject(u.userId())
                .claim("role", u.role().name()).issueTime(Date.from(now)).expirationTime(Date.from(exp)).jwtID(UUID.randomUUID().toString()).build();
        SignedJWT jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.EdDSA).keyID(key.getKeyID()).type(TYPE).build(), claims);
        try {
            jwt.sign(new Ed25519Signer(key));
        } catch (JOSEException e) {
            throw new IllegalStateException("review token signing failed", e);
        }
        return new Issued(jwt.serialize(), exp);
    }

    /** The reviewer, or empty for anything but a valid, current review token of a listed user. */
    public Optional<ReviewUsers.User> verify(String token) {
        return verifyExpiring(token).map(Verified::user);
    }

    /** As {@link #verify}, with the token's expiry. */
    public Optional<Verified> verifyExpiring(String token) {
        if (token == null || token.isEmpty()) return Optional.empty();
        try {
            SignedJWT jwt = SignedJWT.parse(token);
            JWSHeader h = jwt.getHeader();
            if (!JWSAlgorithm.EdDSA.equals(h.getAlgorithm()) || !key.getKeyID().equals(h.getKeyID()) || !TYPE.equals(h.getType())
                    || (h.getCriticalParams() != null && !h.getCriticalParams().isEmpty())) {
                return Optional.empty();
            }
            if (!jwt.verify(new Ed25519Verifier(key.toPublicJWK()))) return Optional.empty();
            JWTClaimsSet c = jwt.getJWTClaimsSet();
            if (!"ledger".equals(c.getIssuer()) || !List.of("review").equals(c.getAudience())) return Optional.empty();
            Instant now = clock.instant();
            if (c.getIssueTime() == null || c.getExpirationTime() == null) return Optional.empty();
            if (now.isAfter(c.getExpirationTime().toInstant().plus(SKEW)) || c.getIssueTime().toInstant().isAfter(now.plus(SKEW))) return Optional.empty();
            if (Duration.between(c.getIssueTime().toInstant(), c.getExpirationTime().toInstant()).compareTo(LIFETIME) > 0) return Optional.empty();
            Instant exp = c.getExpirationTime().toInstant();
            return users.find(c.getSubject()).map(u -> new Verified(u, exp));
        } catch (ParseException | JOSEException | IllegalArgumentException e) {
            return Optional.empty();
        }
    }
}
