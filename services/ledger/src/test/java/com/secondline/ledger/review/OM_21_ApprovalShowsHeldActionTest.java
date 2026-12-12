package com.secondline.ledger.review;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.LedgerDb;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.web.server.LocalServerPort;

/**
 * OM-21 / SEC-10: the checker sees what it approves. approval_detail.held_action = exactly the ADR-011 digest fields of
 * the held action (so it re-digests to action_digest); the untrusted agent_explanation is never stored or served.
 */
@org.springframework.boot.test.context.SpringBootTest(webEnvironment = org.springframework.boot.test.context.SpringBootTest.WebEnvironment.RANDOM_PORT)
class OM_21_ApprovalShowsHeldActionTest {
    @org.springframework.test.context.DynamicPropertySource
    static void db(org.springframework.test.context.DynamicPropertyRegistry r) {
        OM_20_ReviewApiTest.db(r);
    }

    @LocalServerPort int port;
    static final HttpClient CLIENT = HttpClient.newHttpClient();

    JsonNode send(String path, String token, String body) throws Exception {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path)).header("Content-Type", "application/json");
        if (token != null) b.header("Authorization", "Bearer " + token);
        HttpResponse<String> r = CLIENT.send(body == null ? b.GET().build() : b.POST(HttpRequest.BodyPublishers.ofString(body)).build(),
                HttpResponse.BodyHandlers.ofString());
        assertThat(r.statusCode()).as(r.body()).isEqualTo(200);
        return Contracts.MAPPER.readTree(r.body());
    }

    @Test
    void OM_21_approvalDetailCarriesTheHeldActionAndItMatchesTheDigest() throws Exception {
        String[] h = OM_20_ReviewApiTest.hold();
        String token = send("/review/v1/login", null, "{\"user_id\":\"usr_00000104\",\"login_secret\":\"" + OM_20_ReviewApiTest.SECRET + "\"}")
                .get("token").asText();
        JsonNode detail = send("/review/v1/approvals/" + h[2], token, null);
        assertThat(OM_20_ReviewApiTest.SCHEMAS.validate("review/approval_detail.schema.json", detail)).as(detail.toString()).isEmpty();
        JsonNode held = detail.get("held_action");
        assertThat(held).as(detail.toString()).isNotNull();
        assertThat(held.get("type").asText()).isEqualTo("ESCALATE");
        assertThat(held.get("break_id").asText()).isEqualTo("brk_0000F001");
        assertThat(held.has("agent_explanation")).isFalse();
        assertThat(held.has("action_id")).isFalse();
        assertThat(ActionDigest.of(held)).isEqualTo(h[3]);
        // stored as the bound projection, never the raw body
        assertThat(LedgerDb.query(LedgerDb.app(), "SELECT held_action::text FROM ledger.approval_requests WHERE approval_id = ?::uuid", h[2]))
                .doesNotContain("agent_explanation");
        JsonNode page = send("/review/v1/approvals?status=PENDING&limit=100", token, null);
        page.get("items").forEach(i -> assertThat(OM_20_ReviewApiTest.SCHEMAS.validate("review/approval_detail.schema.json", i)).isEmpty());
    }
}
