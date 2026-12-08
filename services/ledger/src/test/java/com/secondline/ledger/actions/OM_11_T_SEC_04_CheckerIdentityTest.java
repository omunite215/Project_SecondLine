package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static com.secondline.ledger.actions.OM_11_ApprovalsTest.CHECKER;
import static com.secondline.ledger.actions.OM_11_ApprovalsTest.code;
import static com.secondline.ledger.actions.OM_11_ApprovalsTest.correction;
import static com.secondline.ledger.actions.OM_11_ApprovalsTest.held;
import static com.secondline.ledger.actions.OM_11_ApprovalsTest.send;
import static com.secondline.ledger.actions.OM_11_ApprovalsTest.world;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-11 · T-SEC-04 · review #98 · ADR-014 Addendum C · ADR-021. The checker is a reviewer identity (usr_), never an
 * agent or service id; the admin (operator-realm) decision route is the SCRIPTED reviewer, off unless
 * {@code ledger.approvals.scripted-checker.enabled}; every decision records whether its checker was HUMAN or SCRIPTED,
 * so maker-checker is never reported as human when it was scripted.
 */
class OM_11_T_SEC_04_CheckerIdentityTest {

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult decide(MockMvc mvc, UUID ns, String approvalId, String digest, String checker) throws Exception {
        ObjectNode d = Contracts.MAPPER.createObjectNode().put("approval_id", approvalId).put("action_digest", digest)
                .put("checker_id", checker).put("decision", "APPROVE").put("reason_code", "CHECKER_APPROVED")
                .put("decided_at", "2026-12-08T12:00:00Z");
        return mvc.perform(post("/admin/v1/ns/" + ns + "/approvals/" + approvalId + "/decision")
                .contentType(MediaType.APPLICATION_JSON).content(d.toString())).andReturn();
    }

    static String decisions(UUID ns) throws Exception {
        return query(app(), "SELECT count(*)::text FROM ledger.approval_decisions WHERE ns = ?", ns);
    }

    @Test
    void T_SEC_04_anotherAgentAsCheckerIsPermissionDenied() throws Exception {
        UUID[] nr = world("full");
        ObjectNode a = correction(nr[1]);
        String id = held(send(nr[0], a));
        MvcResult r = decide(Services.approvalsMvc(true), nr[0], id, ActionDigest.of(a), "agt_00000099");
        assertThat(code(r)).as("an agent id is never a checker, even a different agent's").isEqualTo("PERMISSION_DENIED");
        assertThat(decisions(nr[0])).isEqualTo("0");
    }

    @Test
    void T_SEC_04_aNonReviewerIdAsCheckerIsPermissionDenied() throws Exception {
        UUID[] nr = world("full");
        ObjectNode a = correction(nr[1]);
        String id = held(send(nr[0], a));
        MvcResult r = decide(Services.approvalsMvc(true), nr[0], id, ActionDigest.of(a), "svc_00000099");
        assertThat(code(r)).as("only usr_ identities review").isEqualTo("PERMISSION_DENIED");
        assertThat(decisions(nr[0])).isEqualTo("0");
    }

    @Test
    void T_SEC_04_scriptedRouteIsOffByDefault() throws Exception {
        UUID[] nr = world("full");
        ObjectNode a = correction(nr[1]);
        String id = held(send(nr[0], a));
        MvcResult r = decide(Services.approvalsMvc(false), nr[0], id, ActionDigest.of(a), CHECKER);
        assertThat(r.getResponse().getStatus()).as("flag off: refused, " + r.getResponse().getContentAsString()).isEqualTo(403);
        assertThat(code(r)).as("flag off: the operator realm cannot approve, even with a usr_ checker").isEqualTo("PERMISSION_DENIED");
        assertThat(decisions(nr[0])).isEqualTo("0");
    }

    @Test
    void T_SEC_04_scriptedDecisionIsRecordedAsScripted() throws Exception {
        UUID[] nr = world("full");
        ObjectNode a = correction(nr[1]);
        String id = held(send(nr[0], a));
        MvcResult r = decide(Services.approvalsMvc(true), nr[0], id, ActionDigest.of(a), CHECKER);
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(query(app(), "SELECT checker_kind FROM ledger.approval_decisions WHERE ns = ? AND approval_id = ?::uuid", nr[0], id))
                .isEqualTo("SCRIPTED");
    }

    @Test
    void T_SEC_04_databaseRefusesANonReviewerChecker() throws Exception {
        UUID[] nr = world("full");
        String id = held(send(nr[0], correction(nr[1])));
        assertThatThrownBy(() -> exec(superuser(),
                "INSERT INTO ledger.approval_decisions (ns, approval_id, checker_id, checker_kind, decision, reason_code, action_digest, decided_at)"
                        + " SELECT ns, approval_id, 'agt_00000099', 'SCRIPTED', 'APPROVE', 'CHECKER_APPROVED', action_digest, now()"
                        + " FROM ledger.approval_requests WHERE approval_id = ?::uuid", id))
                .as("defence in depth: the CHECK holds even if the service check is bypassed")
                .hasMessageContaining("approval_decisions_checker_is_reviewer");
        assertThatThrownBy(() -> exec(superuser(),
                "INSERT INTO ledger.approval_decisions (ns, approval_id, checker_id, checker_kind, decision, reason_code, action_digest, decided_at)"
                        + " SELECT ns, approval_id, 'usr_00000099', 'OPERATOR', 'APPROVE', 'CHECKER_APPROVED', action_digest, now()"
                        + " FROM ledger.approval_requests WHERE approval_id = ?::uuid", id))
                .as("checker_kind is HUMAN or SCRIPTED only").hasMessageContaining("checker_kind");
    }

    @Test
    void OM_11_decisionsAndConsumptionsAreImmutable() throws Exception {
        UUID[] nr = world("full");
        ObjectNode a = correction(nr[1]);
        String id = held(send(nr[0], a));
        assertThat(decide(Services.approvalsMvc(true), nr[0], id, ActionDigest.of(a), CHECKER).getResponse().getStatus()).isEqualTo(200);
        assertThat(send(nr[0], a).getResponse().getStatus()).as("commits, consuming the approval").isEqualTo(200);
        for (String t : new String[] {"approval_decisions", "approval_consumptions"}) {
            assertThatThrownBy(() -> exec(superuser(), "UPDATE ledger." + t + " SET approval_id = approval_id WHERE approval_id = ?::uuid", id))
                    .as(t + " UPDATE").hasMessageContaining("immutable");
            assertThatThrownBy(() -> exec(superuser(), "DELETE FROM ledger." + t + " WHERE approval_id = ?::uuid", id))
                    .as(t + " DELETE").hasMessageContaining("immutable");
        }
    }

    @Test
    void OM_11_concurrentReProposalsQueueOneApproval() throws Exception {
        UUID[] nr = world("full");
        ObjectNode a = correction(nr[1]);
        ExecutorService pool = Executors.newFixedThreadPool(4);
        try {
            Callable<String> propose = () -> held(send(nr[0], a.deepCopy().put("action_id", UUID.randomUUID().toString())));
            java.util.List<Future<String>> fs = new java.util.ArrayList<>();
            for (int i = 0; i < 4; i++) fs.add(pool.submit(propose));
            java.util.Set<String> ids = new java.util.HashSet<>();
            for (Future<String> f : fs) ids.add(f.get());
            assertThat(ids).as("every caller gets the same queue entry").hasSize(1);
        } finally {
            pool.shutdownNow();
        }
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.approval_requests WHERE ns = ?", nr[0])).isEqualTo("1");
    }
}
