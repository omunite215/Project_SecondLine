package com.secondline.ledger.review;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.LedgerAuth;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-20 §17 §8 step 4 REQ-013 T-UI-01 SEC-10, ADR-022: the review realm. Reviewer login against the synthetic users,
 * only checkers decide and only as themselves, maker = checker refused, reads are paginated, tokens stay in their realm.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
public class OM_20_ReviewApiTest {
    public static final String SECRET = "review-login-" + "0123456789abcdef".repeat(2);
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @DynamicPropertySource
    public static void db(DynamicPropertyRegistry r) {
        LedgerDb.migrate();
        r.add("spring.datasource.url", LedgerDb::jdbcUrl);
        r.add("spring.datasource.username", () -> "ledger_svc");
        r.add("spring.datasource.password", () -> LedgerDb.APP_PW);
        LedgerAuth.register(r);
        r.add("ledger.review.login-secret", () -> SECRET);
        r.add("ledger.review.users-path", () -> Path.of("src/test/resources/review-users-test.json").toAbsolutePath().toString());
    }

    @Autowired TestRestTemplate http;

    ResponseEntity<String> call(HttpMethod m, String path, String token, String body) {
        HttpHeaders h = new HttpHeaders();
        h.setContentType(MediaType.APPLICATION_JSON);
        if (token != null) h.setBearerAuth(token);
        return http.exchange(path, m, new HttpEntity<>(body, h), String.class);
    }

    static JsonNode json(ResponseEntity<String> r) throws Exception {
        return Contracts.MAPPER.readTree(r.getBody());
    }

    ResponseEntity<String> login(String user, String secret) {
        return call(HttpMethod.POST, "/review/v1/login", null,
                Contracts.MAPPER.createObjectNode().put("user_id", user).put("login_secret", secret).toString());
    }

    public String token(String user) throws Exception {
        ResponseEntity<String> r = login(user, SECRET);
        assertThat(r.getStatusCode().value()).as(r.getBody()).isEqualTo(200);
        return json(r).get("token").asText();
    }

    static void denied(ResponseEntity<String> r) throws Exception {
        assertThat(r.getStatusCode().value()).as(r.getBody()).isEqualTo(403);
        assertThat(json(r).get("error_code").asText()).isEqualTo("PERMISSION_DENIED");
    }

    /** A REVIEW_REQUIRED hold on a fresh full run (maker = agt_00000001); returns {ns, run, approval_id, digest}. */
    public static String[] hold() throws Exception {
        UUID[] nr = OM_05_DecisionLogTest.loadedRun();
        ObjectNode esc = (ObjectNode) CanonicalJson.parse(Files.readString(
                Path.of(System.getProperty("contracts.root"), "examples/tools/escalate_break.input.json")));
        esc.remove("x-validates");
        esc.put("run_id", nr[1].toString()).put("break_id", "brk_0000F001").put("expected_state_version", 0)
                .put("action_id", UUID.randomUUID().toString()).put("idempotency_key", UUID.randomUUID().toString());
        MvcResult r = Services.actionsMvc().perform(post("/internal/v1/ns/" + nr[0] + "/actions").contentType(MediaType.APPLICATION_JSON)
                .header("X-Policy-Decision-Id", UUID.randomUUID().toString()).header("X-Policy-Bundle-Hash", "sha256:" + "b".repeat(64))
                .header("X-Policy-Decision", "REVIEW_REQUIRED").content(esc.toString())).andReturn();
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(202);
        JsonNode receipt = Contracts.MAPPER.readTree(r.getResponse().getContentAsString());
        return new String[] {nr[0].toString(), nr[1].toString(), receipt.get("approval_id").asText(), receipt.get("action_digest").asText()};
    }

    static String decision(String approval, String digest, String checker, String verdict) {
        return Contracts.MAPPER.createObjectNode().put("approval_id", approval).put("action_digest", digest).put("checker_id", checker)
                .put("decision", verdict).put("reason_code", "CHECKER_APPROVED")
                .put("decided_at", java.time.Instant.now().truncatedTo(java.time.temporal.ChronoUnit.SECONDS).toString()).toString();
    }

    @Test
    void OM_20_loginNeedsAListedUserAndTheSecret() throws Exception {
        denied(login("usr_00000101", SECRET.replace('0', '1')));
        denied(login("usr_99999999", SECRET));
        denied(login("usr_00000101", ""));
        ResponseEntity<String> ok = login("usr_00000101", SECRET);
        JsonNode b = json(ok);
        assertThat(SCHEMAS.validate("review/login_response.schema.json", b)).as(b.toString()).isEmpty();
        assertThat(b.get("role").asText()).isEqualTo("checker");
        assertThat(b.get("user_id").asText()).isEqualTo("usr_00000101");
        assertThat(ok.getBody()).doesNotContain(SECRET);
    }

    @Test
    void OM_20_tokensStayInTheirRealm() throws Exception {
        String reviewer = token("usr_00000104");
        denied(call(HttpMethod.GET, "/admin/v1/ns/" + UUID.randomUUID() + "/state-hash", reviewer, null));
        denied(call(HttpMethod.GET, "/internal/v1/ns/" + UUID.randomUUID() + "/runs/" + UUID.randomUUID(), reviewer, null));
        denied(call(HttpMethod.GET, "/review/v1/runs", LedgerAuth.OPERATOR, null));
        denied(call(HttpMethod.GET, "/review/v1/runs", LedgerAuth.service(UUID.randomUUID()), null));
        denied(call(HttpMethod.GET, "/review/v1/runs", null, null));
        denied(call(HttpMethod.GET, "/review/v1/runs", reviewer + "x", null));
    }

    @Test
    void T_UI_01_onlyACheckerDecidesAndOnlyAsItself() throws Exception {
        String[] h = hold();
        String approve = decision(h[2], h[3], "usr_00000101", "APPROVE");
        String path = "/review/v1/approvals/" + h[2] + "/decision";
        for (String reader : new String[] {"usr_00000102", "usr_00000103", "usr_00000104"}) {
            denied(call(HttpMethod.POST, path, token(reader), decision(h[2], h[3], reader, "APPROVE")));
        }
        denied(call(HttpMethod.POST, path, token("usr_00000101"), decision(h[2], h[3], "usr_00000999", "APPROVE"))); // not itself

        JsonNode pending = json(call(HttpMethod.GET, "/review/v1/approvals?status=PENDING&ns=" + h[0], token("usr_00000103"), null));
        assertThat(pending.get("items").findValuesAsText("approval_id")).contains(h[2]);

        ResponseEntity<String> ok = call(HttpMethod.POST, path, token("usr_00000101"), approve);
        assertThat(ok.getStatusCode().value()).as(ok.getBody()).isEqualTo(200);
        assertThat(LedgerDb.query(LedgerDb.app(), "SELECT checker_id || '/' || checker_kind || '/' || decision || '/' || reason_code FROM ledger.approval_decisions"
                + " WHERE approval_id = ?::uuid", h[2])).as("the reviewer realm records a HUMAN checker (ADR-014 Addendum C)")
                .isEqualTo("usr_00000101/HUMAN/APPROVE/CHECKER_APPROVED");
        JsonNode detail = json(call(HttpMethod.GET, "/review/v1/approvals/" + h[2], token("usr_00000104"), null));
        assertThat(detail.get("status").asText()).isEqualTo("APPROVED");
        assertThat(SCHEMAS.validate("review/approval_detail.schema.json", detail)).as(detail.toString()).isEmpty();
        pending.get("items").forEach(i -> assertThat(SCHEMAS.validate("review/approval_detail.schema.json", i)).as(i.toString()).isEmpty());
        assertThat(detail.get("request").get("maker_id").asText()).isEqualTo("agt_00000001");
        assertThat(detail.get("held_receipt").get("decision").asText()).isEqualTo("REVIEW_REQUIRED");
    }

    @Test
    void OM_20_makerCannotApproveOwnHold() throws Exception {
        String[] h = hold(); // maker_id = agt_00000001, who is (in the test users only) also a checker
        denied(call(HttpMethod.POST, "/review/v1/approvals/" + h[2] + "/decision", token("agt_00000001"),
                decision(h[2], h[3], "agt_00000001", "APPROVE")));
        assertThat(LedgerDb.query(LedgerDb.app(), "SELECT count(*)::text FROM ledger.approval_decisions WHERE approval_id = ?::uuid", h[2]))
                .isEqualTo("0");
    }

    @Test
    void OM_20_readsArePagedWithACursor() throws Exception {
        String[] h = hold();
        String t = token("usr_00000104");
        JsonNode runs = json(call(HttpMethod.GET, "/review/v1/runs?ns=" + h[0], t, null));
        assertThat(SCHEMAS.validate("review/page.schema.json", runs)).as(runs.toString()).isEmpty();
        assertThat(runs.get("items").get(0).get("run_id").asText()).isEqualTo(h[1]);
        assertThat(runs.get("items").get(0).get("controls").asText()).isEqualTo("full");
        runs.get("items").forEach(i -> assertThat(SCHEMAS.validate("review/run_summary.schema.json", i)).as(i.toString()).isEmpty());

        JsonNode run = json(call(HttpMethod.GET, "/review/v1/runs/" + h[1], t, null));
        assertThat(run.get("status").asText()).isEqualTo("ACTIVE");
        assertThat(SCHEMAS.validate("review/run_summary.schema.json", run)).as(run.toString()).isEmpty();

        // a second receipt on the chain: a gateway DENY of a schema-valid action (OM-14)
        OM_05_DecisionLogTest.send(UUID.fromString(h[0]), OM_05_DecisionLogTest.entry(UUID.fromString(h[1]))
                .put("action_id", UUID.randomUUID().toString()).put("action_type", "ADJUSTMENT").put("break_id", "brk_0000F001")
                .put("action_digest", "sha256:" + "d".repeat(64)));
        JsonNode r1 = json(call(HttpMethod.GET, "/review/v1/runs/" + h[1] + "/receipts?limit=1", t, null));
        assertThat(r1.get("items")).hasSize(1);
        assertThat(SCHEMAS.validate("receipts/decision_receipt.schema.json", r1.get("items").get(0))).isEmpty();
        assertThat(r1.get("items").get(0).get("decision").asText()).isEqualTo("REVIEW_REQUIRED"); // chain order: seq 1 first
        assertThat(r1.get("next_cursor").isTextual()).isTrue();
        JsonNode r2 = json(call(HttpMethod.GET, "/review/v1/runs/" + h[1] + "/receipts?limit=1&cursor=" + r1.get("next_cursor").asText(), t, null));
        assertThat(r2.get("items")).hasSize(1);
        assertThat(r2.get("items").get(0).get("decision").asText()).isEqualTo("DENY");
        assertThat(r2.get("items").get(0).get("previous_receipt_hash").asText()).isEqualTo(r1.get("items").get(0).get("receipt_hash").asText());
        assertThat(r2.get("next_cursor").isNull()).isTrue();

        ResponseEntity<String> br = call(HttpMethod.GET, "/review/v1/breaks?ns=" + h[0], t, null);
        assertThat(br.getStatusCode().value()).as(br.getBody()).isEqualTo(200);
        JsonNode breaks = json(br);
        assertThat(breaks.get("items").findValuesAsText("break_id")).contains("brk_0000F001");
        breaks.get("items").forEach(i -> assertThat(SCHEMAS.validate("review/break_item.schema.json", i)).as(i.toString()).isEmpty());
        JsonNode decisions = json(call(HttpMethod.GET, "/review/v1/runs/" + h[1] + "/decisions", t, null));
        assertThat(decisions.get("items")).hasSize(1);
        assertThat(SCHEMAS.validate("runs/decision_log_entry.schema.json", decisions.get("items").get(0))).isEmpty();

        ResponseEntity<String> bad = call(HttpMethod.GET, "/review/v1/runs/" + h[1] + "/receipts?limit=1000", t, null);
        assertThat(bad.getStatusCode().value()).isEqualTo(422);
        assertThat(call(HttpMethod.GET, "/review/v1/runs/" + h[1] + "/receipts?cursor=zz", t, null).getStatusCode().value()).isEqualTo(422);
    }
}
