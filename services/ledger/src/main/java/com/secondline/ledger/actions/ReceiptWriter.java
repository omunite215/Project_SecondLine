package com.secondline.ledger.actions;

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
        // One writer per run at a time: actions on different breaks of one run would otherwise both extend the same
        // head (the UNIQUE(run_id, previous_receipt_hash) would refuse the second one as a fork).
        jdbc.sql("SELECT 1 FROM (SELECT pg_advisory_xact_lock(hashtextextended(?, 8))) l").param(c.runId().toString()).query(Integer.class).single();
        var head = jdbc.sql("SELECT seq, receipt_hash FROM ledger.receipts WHERE ns = ? AND run_id = ? ORDER BY seq DESC LIMIT 1")
                .params(c.ns(), c.runId())
                .query((rs, i) -> new Object[] {rs.getInt(1), rs.getString(2)})
                .optional();
        int seq = head.map(h -> (int) h[0] + 1).orElse(1);
        String previous = head.map(h -> (String) h[1]).orElse("GENESIS");

        ObjectNode r = Contracts.MAPPER.createObjectNode()
                .put("receipt_version", "1.0")
                .put("receipt_id", UUID.randomUUID().toString())
                .put("action_id", c.action().actionId())
                .put("action_digest", ActionDigest.of(c.raw()))
                .put("decision", "EXECUTED")
                .put("policy_decision_id", policyDecisionId.toString());
        if (policyBundleHash != null) r.put("policy_bundle_hash", policyBundleHash);
        // D7(e), contracts 2.9.0: a commit passed I3 only in full; off/monitor say it did not run (never VALID).
        r.put("evidence_validation", c.full() ? "VALID" : "NOT_CHECKED");
        if (result.ledgerTransactionId() != null) r.put("ledger_transaction_id", result.ledgerTransactionId().toString());
        r.put("previous_receipt_hash", previous).put("issued_at", at.truncatedTo(ChronoUnit.MILLIS).toString());
        r.put("receipt_hash", hash(r));

        jdbc.sql("""
                        INSERT INTO ledger.receipts (ns, run_id, seq, receipt_id, action_id, receipt, receipt_hash, previous_receipt_hash, issued_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""")
                .params(c.ns(), c.runId(), seq, UUID.fromString(r.get("receipt_id").asText()), UUID.fromString(c.action().actionId()),
                        CanonicalJson.canonicalize(r), r.get("receipt_hash").asText(), previous, java.sql.Timestamp.from(at))
                .update();
        return r;
    }

    static String hash(ObjectNode receipt) {
        ObjectNode copy = receipt.deepCopy();
        copy.remove(EXCLUDE);
        return Digests.sha256Canonical(copy);
    }
}
