package com.secondline.ledger.approvals;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-11 routes (ADR-021): the agent-facing status read (gateway realm, get_approval_status) and the checker decision
 * (operator realm, interim until OM-20 adds the reviewer login). The realms are LedgerSecurityConfig's (OM-07).
 */
@RestController
public class ApprovalController {
    private final JdbcApprovals approvals;
    private final NamespaceRepository namespaces;
    /** ADR-014 Addendum C: the admin route is the SCRIPTED reviewer; off unless the harness/demo env turns it on. */
    private final boolean scriptedCheckerEnabled;

    public ApprovalController(JdbcApprovals approvals, NamespaceRepository namespaces,
            @Value("${ledger.approvals.scripted-checker.enabled:false}") boolean scriptedCheckerEnabled) {
        this.approvals = approvals;
        this.namespaces = namespaces;
        this.scriptedCheckerEnabled = scriptedCheckerEnabled;
    }

    @GetMapping("/internal/v1/ns/{ns}/approvals/{approvalId}")
    public ObjectNode status(@PathVariable UUID ns, @PathVariable UUID approvalId, @RequestParam(name = "run_id", required = false) String runId) {
        namespaces.requireLoaded(ns);
        UUID run;
        try {
            run = UUID.fromString(runId == null ? "" : runId);
        } catch (IllegalArgumentException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "malformed parameter run_id");
        }
        return approvals.status(ns, approvalId, run);
    }

    @PostMapping("/admin/v1/ns/{ns}/approvals/{approvalId}/decision")
    public ObjectNode decide(@PathVariable UUID ns, @PathVariable UUID approvalId, @RequestBody String body) {
        // First, before any read: a disabled route mustn't even reveal whether the namespace exists (ADR-014 Addendum C).
        if (!scriptedCheckerEnabled) {
            throw new LedgerException(ErrorCode.PERMISSION_DENIED, "the scripted reviewer route is disabled");
        }
        namespaces.requireLoaded(ns);
        return approvals.decide(ns, approvalId, body, CheckerKind.SCRIPTED);
    }
}
