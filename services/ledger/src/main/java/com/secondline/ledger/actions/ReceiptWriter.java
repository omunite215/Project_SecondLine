package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.generated.ErrorCode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.Digests;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 D2: the EXECUTED receipt for a commit, chained per run (SH-08 / ADR-012): receipt_hash = sha256 over the JCS
 * of the receipt minus {@link #EXCLUDE}; seq 1 chains from GENESIS. Unsigned: OM-14 adds signatures and checkpoints
 * (ADR-018) and the denial receipts (D7(d)). Inside the commit transaction only.
 */
@Component
public class ReceiptWriter {
    /** decision_receipt.schema.json x-receipt-hash.exclude. */
    static final List<String> EXCLUDE = List.of("receipt_hash", "signature", "signature_key_id");

    private final JdbcClient jdbc;

    public ReceiptWriter(JdbcClient jdbc) {
        this.jdbc = jdbc;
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
        return write(new Draft(c.ns(), c.runId(), c.action().actionId(), c.raw(), decision, null,
                c.full() ? "VALID" : "NOT_CHECKED", ledgerTransactionId, approvalId, policyDecisionId, policyBundleHash), at);
    }

    /**
     * OM-14 (§9: denials are first-class): the DENY receipt of a refused action, in the caller's (new) transaction
     * after the refused one rolled back. evidence_validation says what I3 found only when I3 was the refusal.
     */
    public ObjectNode issueDenied(UUID ns, UUID runId, String actionId, JsonNode raw, ErrorCode code, UUID policyDecisionId,
                                  String policyBundleHash, Instant at) {
        String evidence = switch (code) {
            case EVIDENCE_STALE -> "EVIDENCE_STALE";
            case INSUFFICIENT_EVIDENCE -> "INSUFFICIENT_EVIDENCE";
            default -> "NOT_CHECKED";
        };
        return write(new Draft(ns, runId, actionId, raw, "DENY", code.name(), evidence, null, null, policyDecisionId,
                policyBundleHash), at);
    }

    private record Draft(UUID ns, UUID runId, String actionId, JsonNode raw, String decision, String errorCode,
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
                .put("action_digest", ActionDigest.of(d.raw()))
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

        jdbc.sql("""
                        INSERT INTO ledger.receipts (ns, run_id, seq, receipt_id, action_id, receipt, receipt_hash, previous_receipt_hash, issued_at, decision)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""")
                .params(d.ns(), d.runId(), seq, UUID.fromString(r.get("receipt_id").asText()), UUID.fromString(d.actionId()),
                        CanonicalJson.canonicalize(r), r.get("receipt_hash").asText(), previous, java.sql.Timestamp.from(at), d.decision())
                .update();
        return r;
    }

    static String hash(ObjectNode receipt) {
        ObjectNode copy = receipt.deepCopy();
        copy.remove(EXCLUDE);
        return Digests.sha256Canonical(copy);
    }
}
