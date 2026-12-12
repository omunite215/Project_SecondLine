package com.secondline.gateway.web;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.Ed25519Signer;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.gateway.TestKeys;
import com.secondline.gateway.guard.FakeDurableRuns;
import com.secondline.gateway.guard.Guards;
import com.secondline.gateway.guard.MemoryRunStore;
import com.secondline.gateway.token.SigningKeys;
import com.secondline.gateway.token.SupervisorTokens;
import com.secondline.gateway.token.SupervisorTrust;
import java.time.Clock;
import java.time.Instant;
import java.util.Date;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

/**
 * OM-12 (ADR-014 Addendum B, T-SEC-07 SEC-13): only the supervisor's service token halts a run; the halt is durable
 * first, idempotent, and a mirror failure asks for a retry.
 */
class OM_12_HaltControllerTest {
    static final UUID NS = UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    final MemoryRunStore store = new MemoryRunStore();
    final FakeDurableRuns durable = new FakeDurableRuns();
    final MockMvc mvc = MockMvcBuilders.standaloneSetup(new HaltController(
                    new SupervisorTokens(SupervisorTrust.load(TestKeys.supervisorPublicPath()), Clock.systemUTC()),
                    Guards.memory(100, store, durable, Clock.systemUTC())))
            .setControllerAdvice(new ErrorAdvice()).build();

    static String token(SigningKeys keys, String iss, String sub, String aud, Instant iat, Instant exp) throws Exception {
        SignedJWT jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.EdDSA).keyID(keys.publicJwk().getKeyID())
                .type(new JOSEObjectType("sl-svc+jwt")).build(),
                new JWTClaimsSet.Builder().issuer(iss).subject(sub).audience(aud).issueTime(Date.from(iat))
                        .expirationTime(Date.from(exp)).jwtID(UUID.randomUUID().toString()).build());
        jwt.sign(new Ed25519Signer(keys.privateJwk()));
        return jwt.serialize();
    }

    static String good() throws Exception {
        Instant now = Instant.now();
        return token(TestKeys.supervisorKeys(), "secondline-supervisor", "supervisor", "gateway-internal", now, now.plusSeconds(60));
    }

    MvcResult halt(UUID run, String bearer, String body) throws Exception {
        var req = post("/internal/v1/ns/" + NS + "/runs/" + run + ":halt").contentType(MediaType.APPLICATION_JSON).content(body);
        if (bearer != null) req.header("Authorization", "Bearer " + bearer);
        return mvc.perform(req).andReturn();
    }

    static JsonNode json(MvcResult r) throws Exception {
        return Contracts.MAPPER.readTree(r.getResponse().getContentAsString());
    }

    static void denied(MvcResult r) throws Exception {
        assertThat(r.getResponse().getStatus()).isEqualTo(403);
        assertThat(json(r).get("error_code").asText()).isEqualTo("PERMISSION_DENIED");
    }

    @Test
    void T_SEC_07_supervisorHaltsDurablyAndIdempotently() throws Exception {
        UUID run = UUID.randomUUID();
        MvcResult r = halt(run, good(), "{\"reason\":\"INVARIANT_VIOLATION\",\"invariant\":\"I10\"}");
        assertThat(r.getResponse().getStatus()).isEqualTo(200);
        assertThat(SCHEMAS.validate("runs/run_status.schema.json", json(r))).isEmpty();
        assertThat(durable.status(NS, run).reason()).isEqualTo("INVARIANT_VIOLATION");
        assertThat(store.haltReason(run)).isEqualTo("INVARIANT_VIOLATION");
        MvcResult again = halt(run, good(), "{\"reason\":\"OPERATOR\"}");
        assertThat(json(again).get("halt_reason").asText()).isEqualTo("INVARIANT_VIOLATION");
    }

    @Test
    void OM_12_anythingButAValidSupervisorTokenIsDenied() throws Exception {
        Instant now = Instant.now();
        String body = "{\"reason\":\"OPERATOR\"}";
        denied(halt(UUID.randomUUID(), null, body));
        denied(halt(UUID.randomUUID(), "not-a-jwt", body));
        SigningKeys other = SigningKeys.generate("sup-svc-test-v1"); // same kid, different key: signature fails
        denied(halt(UUID.randomUUID(), token(other, "secondline-supervisor", "supervisor", "gateway-internal", now, now.plusSeconds(60)), body));
        SigningKeys k = TestKeys.supervisorKeys();
        denied(halt(UUID.randomUUID(), token(k, "secondline-gateway", "gateway", "ledger", now, now.plusSeconds(60)), body)); // wrong identity
        denied(halt(UUID.randomUUID(), token(k, "secondline-supervisor", "supervisor", "ledger", now, now.plusSeconds(60)), body)); // wrong aud
        denied(halt(UUID.randomUUID(), token(k, "secondline-supervisor", "supervisor", "gateway-internal", now.minusSeconds(900), now.minusSeconds(600)), body)); // expired
        denied(halt(UUID.randomUUID(), token(k, "secondline-supervisor", "supervisor", "gateway-internal", now, now.plusSeconds(3600)), body)); // > 5 min lifetime
        // a real agent run token (the run-signing key) is not a supervisor token, and the 403 carries no run detail
        SigningKeys runKey = SigningKeys.load(java.nio.file.Path.of(TestKeys.path()));
        MvcResult a = halt(UUID.randomUUID(), token(runKey, "secondline-gateway", "agt_00000001", "secondline-tools", now, now.plusSeconds(60)), body);
        denied(a);
        assertThat(a.getResponse().getContentAsString()).doesNotContain("halt_reason").doesNotContain("status");
        assertThat(durable.statusReads.get()).isZero(); // nothing reached the ledger
    }

    @Test
    void OM_12_badBodyIs422AndMirrorFailureIs503() throws Exception {
        UUID run = UUID.randomUUID();
        MvcResult bad = halt(run, good(), "{\"reason\":\"INVARIANT_VIOLATION\"}");
        assertThat(bad.getResponse().getStatus()).isEqualTo(422);
        assertThat(durable.status(NS, run).halted()).isFalse();
        store.down = true;
        MvcResult r = halt(run, good(), "{\"reason\":\"OPERATOR\"}");
        assertThat(r.getResponse().getStatus()).isEqualTo(503);
        assertThat(json(r).get("error_code").asText()).isEqualTo("RETRYABLE_UNAVAILABLE");
        assertThat(durable.status(NS, run).halted()).isTrue(); // durable already; the supervisor's retry completes the mirror
    }
}
