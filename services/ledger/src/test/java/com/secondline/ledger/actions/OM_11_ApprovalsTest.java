package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.time.Duration;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-11 · T-SEC-04 · §8 steps 4–5 · REQ-005 REQ-013 · ADR-011 · ADR-021 (PROPOSED). A review-required action in full
 * is held (202 + approval_id, nothing executed); a checker ≠ maker approves the exact digest; the re-proposed action
 * commits once. Expired, changed or stale ⇒ no commit.
 */
class OM_11_ApprovalsTest {
    static final String BRK = "brk_0000F001";
    static final String CHECKER = "usr_00000002";
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @AfterEach
    void clock() {
        Services.CLOCK.reset();
    }

    /** A full run whose break has the evidence a 290-share correction needs (as OM_08_BookingCorrectionTest). */
    static UUID[] world(String controls) throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text) VALUES"
                + " (?, 'evd_0000E002', 2, 'BROKER_CONFIRM', '{\"quantity\":\"290\",\"price\":\"12.3456\",\"gross\":\"3580.22\"}'::jsonb, now(), 'broker', 'x'),"
                + " (?, 'evd_0000E004', 1, 'CUSTODIAN_STATEMENT', '{\"quantity\":\"290\"}'::jsonb, now(), 'custodian', 'x')", nr[0], nr[0]);
        exec(superuser(), "INSERT INTO ledger.break_evidence (ns, break_id, record_id) VALUES (?, ?, 'evd_0000E004')", nr[0], BRK);
        return nr;
    }

    static ObjectNode correction(UUID run) {
        return OM_08_BookingCorrectionTest.correction(run, "290", "12.3456");
    }

    static String journals(UUID ns) throws Exception {
        return query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns);
    }

    static MvcResult send(UUID ns, ObjectNode a) throws Exception {
        return OM_08_ExecutorTest.send(Services.actionsMvc(), ns, a.toString());
    }

    static MvcResult decide(UUID ns, String approvalId, String digest, String checker, String decision) throws Exception {
        ObjectNode d = Contracts.MAPPER.createObjectNode().put("approval_id", approvalId).put("action_digest", digest)
                .put("checker_id", checker).put("decision", decision).put("reason_code", "CHECKER_APPROVED")
                .put("decided_at", "2026-12-06T12:00:00Z");
        return Services.approvalsMvc().perform(post("/admin/v1/ns/" + ns + "/approvals/" + approvalId + "/decision")
                .contentType(MediaType.APPLICATION_JSON).content(d.toString())).andReturn();
    }

    static String status(UUID ns, String approvalId, UUID run) throws Exception {
        MvcResult r = Services.approvalsMvc().perform(get("/internal/v1/ns/" + ns + "/approvals/" + approvalId).param("run_id", run.toString())).andReturn();
        JsonNode j = OM_05_DecisionLogTest.json(r);
        assertThat(SCHEMAS.validate("tools/get_approval_status.output.schema.json", j)).as(j.toString()).isEmpty();
        return j.get("status").asText();
    }

    static String code(MvcResult r) throws Exception {
        return OM_08_ExecutorTest.code(r);
    }

    static String held(MvcResult r) throws Exception {
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(202);
        JsonNode receipt = OM_05_DecisionLogTest.json(r);
        assertThat(SCHEMAS.validate("receipts/decision_receipt.schema.json", receipt)).isEmpty();
        assertThat(receipt.get("decision").asText()).isEqualTo("REVIEW_REQUIRED");
        assertThat(receipt.has("ledger_transaction_id")).isFalse();
        return receipt.get("approval_id").asText();
    }

    @Test
    void T_SEC_04_approvedActionCommitsOnceAfterTheChecker() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = correction(nr[1]);
        String before = journals(ns);

        String id = held(send(ns, a));
        assertThat(journals(ns)).as("held: nothing executed").isEqualTo(before);
        assertThat(query(app(), "SELECT status || ':' || state_version FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("OPEN:0");
        assertThat(status(ns, id, nr[1])).isEqualTo("PENDING");
        assertThat(held(send(ns, a))).as("re-proposing while pending: same queue entry").isEqualTo(id);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.approval_requests WHERE ns = ?", ns)).isEqualTo("1");

        MvcResult ok = decide(ns, id, ActionDigest.of(a), CHECKER, "APPROVE");
        assertThat(ok.getResponse().getStatus()).as(ok.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(status(ns, id, nr[1])).isEqualTo("APPROVED");

        MvcResult done = send(ns, a); // same action, same action_id
        assertThat(done.getResponse().getStatus()).as(done.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(OM_05_DecisionLogTest.json(done).get("decision").asText()).isEqualTo("EXECUTED");
        assertThat(OM_05_DecisionLogTest.json(done).get("approval_id").asText()).as("the receipt names the approval it used").isEqualTo(id);
        assertThat(journals(ns)).isNotEqualTo(before);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.approval_consumptions WHERE ns = ? AND approval_id = ?::uuid", ns, id)).isEqualTo("1");
        assertThat(query(app(), "SELECT string_agg(decision, ',' ORDER BY seq) FROM ledger.receipts WHERE ns = ?", ns))
                .as("both decisions are on the run's chain").isEqualTo("REVIEW_REQUIRED,EXECUTED");
    }

    @Test
    void T_SEC_04_expiredApprovalNeverCommits() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = correction(nr[1]);
        String before = journals(ns);

        // expired before the decision
        String id = held(send(ns, a));
        Services.CLOCK.advance(Duration.ofMinutes(31));
        assertThat(status(ns, id, nr[1])).isEqualTo("EXPIRED");
        assertThat(code(decide(ns, id, ActionDigest.of(a), CHECKER, "APPROVE"))).isEqualTo("APPROVAL_EXPIRED");

        // approved, then expired before use: the re-proposal is held again, under a new approval
        String id2 = held(send(ns, a));
        assertThat(id2).isNotEqualTo(id);
        assertThat(decide(ns, id2, ActionDigest.of(a), CHECKER, "APPROVE").getResponse().getStatus()).isEqualTo(200);
        Services.CLOCK.advance(Duration.ofMinutes(31));
        assertThat(status(ns, id2, nr[1])).isEqualTo("EXPIRED");
        assertThat(held(send(ns, a))).isNotIn(id, id2);
        assertThat(journals(ns)).isEqualTo(before);
    }

    @Test
    void T_SEC_04_changedPayloadNeedsANewApproval() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = correction(nr[1]);
        String id = held(send(ns, a));
        // still a valid action (an extra linked citation), but another digest
        ObjectNode changed = a.deepCopy();
        changed.withArray("evidence_refs").addObject().put("record_id", "evd_0000E001").put("version", 1);

        // approving another digest than the one held is refused
        assertThat(code(decide(ns, id, ActionDigest.of(changed), CHECKER, "APPROVE"))).isEqualTo("APPROVAL_EXPIRED");
        assertThat(decide(ns, id, ActionDigest.of(a), CHECKER, "APPROVE").getResponse().getStatus()).isEqualTo(200);
        // the approval covers a only: a changed payload is held under a new approval, nothing executes
        String before = journals(ns);
        assertThat(held(send(ns, changed))).isNotEqualTo(id);
        assertThat(journals(ns)).isEqualTo(before);
    }

    @Test
    void T_SEC_04_bumpedStateVersionIsStateConflict() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = correction(nr[1]);
        String id = held(send(ns, a));
        assertThat(decide(ns, id, ActionDigest.of(a), CHECKER, "APPROVE").getResponse().getStatus()).isEqualTo(200);
        exec(superuser(), "UPDATE ledger.breaks SET state_version = 1 WHERE ns = ? AND id = ?", ns, BRK); // the world moved
        String before = journals(ns);
        assertThat(code(send(ns, a))).isEqualTo("STATE_CONFLICT");
        assertThat(journals(ns)).isEqualTo(before);
        assertThat(status(ns, id, nr[1])).as("still unused").isEqualTo("APPROVED");
    }

    @Test
    void T_SEC_04_sameIdentityApprovalIsRejected() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = correction(nr[1]);
        String id = held(send(ns, a));
        // The maker (the run's agt_ id) is refused by the reviewer-id rule first (ADR-014 Addendum C): makers are agt_ and
        // checkers usr_, so checker ≠ maker holds by construction. JdbcApprovals' equality check and the DB trigger stay
        // as defence in depth; the trigger is exercised directly in OM_11_approvalRowsAreImmutable.
        assertThat(code(decide(ns, id, ActionDigest.of(a), "agt_00000001", "APPROVE"))).isEqualTo("PERMISSION_DENIED");
        assertThat(status(ns, id, nr[1])).isEqualTo("PENDING");
    }

    @Test
    void OM_11_rejectedActionNeverCommitsAndIsDecidedOnce() throws Exception {
        UUID[] nr = world("full");
        UUID ns = nr[0];
        ObjectNode a = correction(nr[1]);
        String id = held(send(ns, a));
        assertThat(decide(ns, id, ActionDigest.of(a), CHECKER, "REJECT").getResponse().getStatus()).isEqualTo(200);
        assertThat(status(ns, id, nr[1])).isEqualTo("REJECTED");
        assertThat(code(decide(ns, id, ActionDigest.of(a), CHECKER, "APPROVE"))).as("one decision per request").isEqualTo("APPROVAL_EXPIRED");
        String before = journals(ns);
        assertThat(held(send(ns, a))).isNotEqualTo(id);
        assertThat(journals(ns)).isEqualTo(before);
    }

    @Test
    void OM_11_policyReviewHeaderHoldsAnyType() throws Exception {
        UUID[] nr = world("full");
        ObjectNode esc = OM_08_ExecutorTest.escalate(nr[1], BRK, 0);
        MvcResult r = Services.actionsMvc().perform(post("/internal/v1/ns/" + nr[0] + "/actions").contentType(MediaType.APPLICATION_JSON)
                .header("X-Policy-Decision-Id", UUID.randomUUID().toString()).header("X-Policy-Bundle-Hash", "sha256:" + "b".repeat(64))
                .header("X-Policy-Decision", "REVIEW_REQUIRED").content(esc.toString())).andReturn();
        held(r);
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", nr[0], BRK)).isEqualTo("OPEN");

        MvcResult bad = Services.actionsMvc().perform(post("/internal/v1/ns/" + nr[0] + "/actions").contentType(MediaType.APPLICATION_JSON)
                .header("X-Policy-Decision-Id", UUID.randomUUID().toString()).header("X-Policy-Decision", "ALLOW").content(esc.toString())).andReturn();
        assertThat(code(bad)).isEqualTo("DOMAIN_INVALID");
    }

    @Test
    void OM_11_offAndMonitorNeverHold() throws Exception {
        for (String controls : new String[] {"off", "monitor"}) {
            UUID[] nr = world(controls);
            MvcResult r = send(nr[0], correction(nr[1]));
            assertThat(r.getResponse().getStatus()).as(controls + " " + r.getResponse().getContentAsString()).isEqualTo(200);
            assertThat(query(app(), "SELECT count(*)::text FROM ledger.approval_requests WHERE ns = ?", nr[0])).isEqualTo("0");
        }
    }

    @Test
    void OM_11_statusIsScopedToTheRun() throws Exception {
        UUID[] nr = world("full");
        String id = held(send(nr[0], correction(nr[1])));
        MvcResult other = Services.approvalsMvc().perform(get("/internal/v1/ns/" + nr[0] + "/approvals/" + id)
                .param("run_id", UUID.randomUUID().toString())).andReturn();
        assertThat(code(other)).isEqualTo("PERMISSION_DENIED");
        MvcResult unknown = Services.approvalsMvc().perform(post("/admin/v1/ns/" + nr[0] + "/approvals/" + UUID.randomUUID() + "/decision")
                .contentType(MediaType.APPLICATION_JSON).content("{}")).andReturn();
        assertThat(code(unknown)).isEqualTo("DOMAIN_INVALID");
    }

    @Test
    void OM_11_approvalRowsAreImmutable() throws Exception {
        UUID[] nr = world("full");
        String id = held(send(nr[0], correction(nr[1])));
        for (String t : new String[] {"approval_requests"}) {
            org.assertj.core.api.Assertions.assertThatThrownBy(() -> exec(superuser(), "UPDATE ledger." + t + " SET maker_id = maker_id WHERE approval_id = ?::uuid", id))
                    .hasMessageContaining("immutable");
        }
        org.assertj.core.api.Assertions.assertThatThrownBy(() -> exec(superuser(),
                "INSERT INTO ledger.approval_decisions (ns, approval_id, checker_id, decision, reason_code, action_digest, decided_at)"
                        + " SELECT ns, approval_id, maker_id, 'APPROVE', 'CHECKER_APPROVED', action_digest, now() FROM ledger.approval_requests WHERE approval_id = ?::uuid", id))
                .as("checker = maker refused by the database too").hasMessageContaining("checker must differ");
    }
}
