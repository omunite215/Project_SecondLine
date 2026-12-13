package com.secondline.ledger.security;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.nimbusds.jose.JOSEObjectType;
import com.secondline.gateway.token.SigningKeys;
import com.secondline.ledger.LedgerAuth;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import org.junit.jupiter.api.Test;

/**
 * OM-34 (ADR-024) §8 §11 SEC-02: the ledger's supervisor realm trusts one key, the PUBLIC half of the supervisor
 * service key, and only tokens minted for it (aud ledger-supervisor). The gateway's halt token (aud
 * gateway-internal) is refused here; header before signature, trusted key only, 30 s skew, at most 5 min life.
 */
class OM_34_SupervisorTokenVerifierTest {
    static final JOSEObjectType SVC = new JOSEObjectType("sl-svc+jwt");

    SupervisorTokenVerifier verifier() {
        return new SupervisorTokenVerifier(SupervisorTrust.load(LedgerAuth.supervisorJwkPath()), Clock.systemUTC());
    }

    @Test
    void OM_34_acceptsValidToken() {
        assertThat(verifier().verify(LedgerAuth.supervisor())).isTrue();
    }

    @Test
    void OM_34_rejectsGatewayAudience() {
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, SVC, c -> c.audience("gateway-internal")))).isFalse();
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, SVC,
                c -> c.audience(List.of("ledger-supervisor", "gateway-internal"))))).isFalse();
    }

    @Test
    void OM_34_rejectsUntrustedKid() {
        SigningKeys other = SigningKeys.generate("sl-sup-other00001");
        assertThat(verifier().verify(LedgerAuth.supervisorForge(other, SVC, c -> c))).isFalse();
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SERVICE, SVC, c -> c))).isFalse(); // gateway key
    }

    @Test
    void OM_34_rejectsWrongTypIssuerOrSubject() {
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, null, c -> c))).isFalse();
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, new JOSEObjectType("sl-run+jwt"), c -> c))).isFalse();
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, SVC, c -> c.issuer("secondline-gateway")))).isFalse();
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, SVC, c -> c.subject("gateway")))).isFalse();
    }

    @Test
    void OM_34_rejectsLifetimeOver5Min() {
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, SVC,
                c -> c.expirationTime(Date.from(Instant.now().plusSeconds(301)))))).isFalse();
    }

    @Test
    void OM_34_rejectsExpiredBeyondSkew() {
        Instant past = Instant.now().minusSeconds(600);
        assertThat(verifier().verify(LedgerAuth.supervisorForge(LedgerAuth.SUPERVISOR, SVC, c -> c.issueTime(Date.from(past))
                .notBeforeTime(Date.from(past)).expirationTime(Date.from(past.plusSeconds(60)))))).isFalse();
    }

    @Test
    void OM_34_rejectsGarbage() {
        assertThat(verifier().verify(null)).isFalse();
        assertThat(verifier().verify("")).isFalse();
        assertThat(verifier().verify("not-a-jwt")).isFalse();
    }

    @Test
    void OM_34_unsetKeyTrustsNothing() {
        SupervisorTokenVerifier none = new SupervisorTokenVerifier(SupervisorTrust.load(""), Clock.systemUTC());
        assertThat(none.verify(LedgerAuth.supervisor())).isFalse();
    }

    @Test
    void OM_34_privateKeyFileIsRefused() throws Exception {
        Path f = Files.createTempFile("supervisor-private", ".jwk");
        f.toFile().deleteOnExit();
        Files.writeString(f, LedgerAuth.SUPERVISOR.privateJwk().toJSONString());
        assertThatThrownBy(() -> SupervisorTrust.load(f.toString())).isInstanceOf(IllegalStateException.class);
    }
}
