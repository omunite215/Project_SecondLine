package com.secondline.gateway.web;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.TestKeys;
import com.secondline.gateway.guard.RedisEpoch;
import com.secondline.gateway.guard.StoreUnavailable;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/** OM-36 (ADR-014 Addendum F): GET /v1/redis-epoch is operator-only, read-only and fails closed. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class OM_36_RedisEpochRouteTest {
    static final String OPERATOR = "om36-operator-token-0123456789abcdef";
    static final String ID = "3f7a9c1e5b2d4086a1c9e7f3b5d2a8c4e6f10293";
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @DynamicPropertySource
    static void config(DynamicPropertyRegistry r) {
        r.add("gateway.signing-jwk-path", TestKeys::path);
        r.add("gateway.service-jwk-path", TestKeys::servicePath);
        r.add("gateway.supervisor-jwk-path", TestKeys::supervisorPublicPath);
        r.add("gateway.ledger-url", () -> "http://127.0.0.1:1");
        r.add("gateway.opa-url", () -> "http://127.0.0.1:1");
        r.add("gateway.operator-token", () -> OPERATOR);
    }

    @Autowired
    TestRestTemplate http;

    @MockitoBean
    RedisEpoch epoch;

    @BeforeEach
    void reset() {
        Mockito.reset(epoch);
    }

    ResponseEntity<String> get(String auth) {
        HttpHeaders h = new HttpHeaders();
        if (auth != null) h.set("Authorization", auth);
        return http.exchange("/v1/redis-epoch", HttpMethod.GET, new HttpEntity<>(h), String.class);
    }

    static void contractError(ResponseEntity<String> r, ErrorCode code) {
        assertThat(r.getStatusCode().value()).isEqualTo(code.httpStatus().orElseThrow());
        JsonNode body = CanonicalJson.parse(r.getBody());
        assertThat(SCHEMAS.validate("error_response.schema.json", body)).isEmpty();
        assertThat(body.path("error_code").asText()).isEqualTo(code.name());
        assertThat(r.getBody()).doesNotContain(ID).doesNotContain(OPERATOR);
    }

    @Test
    void OM_36_epoch_is_operator_only_T_SEC_01() {
        when(epoch.read()).thenReturn(ID);
        contractError(get(null), ErrorCode.PERMISSION_DENIED);
        contractError(get("Bearer wrong-" + OPERATOR), ErrorCode.PERMISSION_DENIED);
        contractError(get("Bearer " + OPERATOR.substring(1)), ErrorCode.PERMISSION_DENIED);
        contractError(get("Bearer eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJydW4ifQ.c2ln"), ErrorCode.PERMISSION_DENIED); // run-token shape
        contractError(get(OPERATOR), ErrorCode.PERMISSION_DENIED); // no Bearer scheme
        verify(epoch, never()).read(); // Redis isn't touched before the credential checks out

        ResponseEntity<String> ok = get("Bearer " + OPERATOR);
        assertThat(ok.getStatusCode().value()).isEqualTo(200);
        JsonNode body = CanonicalJson.parse(ok.getBody());
        assertThat(SCHEMAS.validate("runs/redis_epoch.schema.json", body)).isEmpty();
        assertThat(body.path("redis_run_id").asText()).isEqualTo(ID);
    }

    @Test
    void OM_36_redis_down_is_503_never_stale_S8_REQ_007() {
        when(epoch.read()).thenReturn(ID);
        assertThat(get("Bearer " + OPERATOR).getStatusCode().value()).isEqualTo(200);
        when(epoch.read()).thenThrow(new StoreUnavailable("redis: RedisConnectionException", null));
        contractError(get("Bearer " + OPERATOR), ErrorCode.RETRYABLE_UNAVAILABLE); // no remembered id is served
    }

    @Test
    void OM_36_only_get_is_served_S8() {
        when(epoch.read()).thenReturn(ID);
        HttpHeaders h = new HttpHeaders();
        h.set("Authorization", "Bearer " + OPERATOR);
        ResponseEntity<String> r = http.exchange("/v1/redis-epoch", HttpMethod.POST, new HttpEntity<>("{}", h), String.class);
        assertThat(r.getStatusCode().value()).isNotEqualTo(200);
        verify(epoch, never()).read();
    }
}
