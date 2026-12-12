package com.secondline.ledger.actions;

import com.secondline.contracts.generated.ErrorCode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.Digests;
import com.secondline.ledger.receipts.ReceiptPolicy;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * One receipt per decision (§9), chained per run (SH-08 / ADR-012): receipt_hash = sha256 over the JCS of the receipt
 * minus {@link #EXCLUDE}; seq 1 chains from GENESIS. EXECUTED (OM-08), REVIEW_REQUIRED (OM-11) and DENY (OM-14). With a
 * {@link ReceiptPolicy} (OM-14, ADR-018): a signed checkpoint every N receipts of the run, in the same transaction, and
 * per-receipt signatures when sign-each is on. Without one (unit tests, migrator): unsigned, no checkpoints.
 */
@Component
public class ReceiptWriter {
    /**
     * The one denial-receipt rule (review #100, ADR-018 Addendum A), for the executor and the gateway decision log alike:
     * a DENY receipt is written iff the call carried a schema-valid action (its digest is known), the run is registered,
     * there is a policy decision id, and the code is NOT in this set. PERMISSION_DENIED is an unauthenticated or
     * unregistered caller and RETRYABLE_UNAVAILABLE an infrastructure failure: neither is a decision on the action.
     */
    public static final java.util.Set<ErrorCode> NO_RECEIPT =
            java.util.Collections.unmodifiableSet(java.util.EnumSet.of(ErrorCode.PERMISSION_DENIED, ErrorCode.RETRYABLE_UNAVAILABLE));

    /** decision_receipt.schema.json x-receipt-hash.exclude. */
    static final List<String> EXCLUDE = List.of("receipt_hash", "signature", "signature_key_id");

    private final JdbcClient jdbc;
    private final ReceiptPolicy policy;

    public ReceiptWriter(JdbcClient jdbc) {
        this(jdbc, (ReceiptPolicy) null);
    }

    public ReceiptWriter(JdbcClient jdbc, ReceiptPolicy policy) {
        this.jdbc = jdbc;
        this.policy = policy;
    }

    @org.springframework.beans.factory.annotation.Autowired
    public ReceiptWriter(JdbcClient jdbc, org.springframework.beans.factory.ObjectProvider<ReceiptPolicy> policy) {
        this(jdbc, policy.getIfAvailable());
    }

    public ObjectNode issue(ActionContext c, ActionHandler.Result result, UUID policyDecisionId, String policyBundleHash, Instant at) {
        return issue(c, result, null, policyDecisionId, policyBundleHash, at);
    }

    /** OM-11: an executed action names the approval it consumed (null when none was needed). */
    public ObjectNode issue(ActionContext c, ActionHandler.Result result, UUID approvalId, UUID policyDecisionId, String policyBundleHash,
                            Instant at) {
        return issue(c, "EXECUTED", result.ledgerTransactionId(), approvalId, policyDecisionId, policyBundleHash, at);
    }

    /** OM-11: the REVIEW_REQUIRED receipt of a held action, chained like any other (§9: one receipt per decision). */
    public ObjectNode issueHeld(ActionContext c, UUID approvalId, UUID policyDecisionId, String policyBundleHash, Instant at) {
        return issue(c, "REVIEW_REQUIRED", null, approvalId, policyDecisionId, policyBundleHash, at);
    }

    private ObjectNode issue(ActionContext c, String decision, UUID ledgerTransactionId, UUID approvalId, UUID policyDecisionId,
                             String policyBundleHash, Instant at) {
        return write(new Draft(c.ns(), c.runId(), c.action().actionId(), ActionDigest.of(c.raw()), decision, null,
                c.full() ? "VALID" : "NOT_CHECKED", ledgerTransactionId, approvalId, policyDecisionId, policyBundleHash), at);
    }

    /**
     * OM-14 (§9: denials are first-class): the DENY receipt of a refused action, in the caller's (new) transaction
     * after the refused one rolled back. evidence_validation says what I3 found only when I3 was the refusal.
     */
    public ObjectNode issueDenied(UUID ns, UUID runId, String actionId, String actionDigest, ErrorCode code, UUID policyDecisionId,
                                  String policyBundleHash, Instant at) {
        String evidence = code == ErrorCode.EVIDENCE_STALE ? "EVIDENCE_STALE"
                : code == ErrorCode.INSUFFICIENT_EVIDENCE ? "INSUFFICIENT_EVIDENCE" : "NOT_CHECKED";
        return write(new Draft(ns, runId, actionId, actionDigest, "DENY", code == null ? null : code.name(), evidence, null, null,
                policyDecisionId, policyBundleHash), at);
    }

    private record Draft(UUID ns, UUID runId, String actionId, String actionDigest, String decision, String errorCode,
                         String evidenceValidation, UUID ledgerTransactionId, UUID approvalId, UUID policyDecisionId,
                         String policyBundleHash) {}

    private ObjectNode write(Draft d, Instant at) {
        // One writer per run at a time: actions on different breaks of one run would otherwise both extend the same
        // head (the UNIQUE(run_id, previous_receipt_hash) would refuse the second one as a fork).
        jdbc.sql("SELECT 1 FROM (SELECT pg_advisory_xact_lock(hashtextextended(?, 8))) l").param(d.runId().toString()).query(Integer.class).single();
        var head = jdbc.sql("SELECT seq, receipt_hash FROM ledger.receipts WHERE ns = ? AND run_id = ? ORDER BY seq DESC LIMIT 1")
                .params(d.ns(), d.runId())
                .query((rs, i) -> new Object[] {rs.getInt(1), rs.getString(2)})
                .optional();
        int seq = head.map(h -> (int) h[0] + 1).orElse(1);
        String previous = head.map(h -> (String) h[1]).orElse("GENESIS");

        ObjectNode r = Contracts.MAPPER.createObjectNode()
                .put("receipt_version", "1.0")
                .put("receipt_id", UUID.randomUUID().toString())
                .put("action_id", d.actionId())
                .put("action_digest", d.actionDigest())
                .put("decision", d.decision())
                .put("policy_decision_id", d.policyDecisionId().toString());
        if (d.policyBundleHash() != null) r.put("policy_bundle_hash", d.policyBundleHash());
        // D7(e), contracts 2.9.0: a commit passed I3 only in full; off/monitor say it did not run (never VALID).
        r.put("evidence_validation", d.evidenceValidation());
        if (d.errorCode() != null) r.put("error_code", d.errorCode());
        if (d.approvalId() != null) r.put("approval_id", d.approvalId().toString());
        if (d.ledgerTransactionId() != null) r.put("ledger_transaction_id", d.ledgerTransactionId().toString());
        r.put("previous_receipt_hash", previous).put("issued_at", at.truncatedTo(ChronoUnit.MILLIS).toString());
        r.put("receipt_hash", hash(r));
        if (policy != null && policy.signEach()) {
            r.put("signature_key_id", policy.signer().keyId()).put("signature", policy.signer().sign(r.get("receipt_hash").asText()));
        }

        jdbc.sql("""
                        INSERT INTO ledger.receipts (ns, run_id, seq, receipt_id, action_id, receipt, receipt_hash, previous_receipt_hash, issued_at, decision)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""")
                .params(d.ns(), d.runId(), seq, UUID.fromString(r.get("receipt_id").asText()), UUID.fromString(d.actionId()),
                        CanonicalJson.canonicalize(r), r.get("receipt_hash").asText(), previous, java.sql.Timestamp.from(at), d.decision())
                .update();
        if (policy != null && seq % policy.checkpointEvery() == 0) {
            policy.checkpoints().at(d.ns(), d.runId(), seq, r.get("receipt_hash").asText(), at); // still under the run lock
        }
        return r;
    }

    static String hash(ObjectNode receipt) {
        ObjectNode copy = receipt.deepCopy();
        copy.remove(EXCLUDE);
        return Digests.sha256Canonical(copy);
    }
}
