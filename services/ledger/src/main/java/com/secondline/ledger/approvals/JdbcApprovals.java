package com.secondline.ledger.approvals;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ActionType;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.journal.Db;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.actions.ActionContext;
import com.secondline.ledger.actions.Approvals;
import com.secondline.ledger.actions.EvidenceValidator;
import com.secondline.ledger.actions.ReceiptWriter;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * OM-11 over V010 (ADR-021). Status is derived from the three immutable tables: a decision REJECT ⇒ REJECTED; an
 * unconsumed request (undecided or approved) past expires_at ⇒ EXPIRED; else APPROVED / PENDING. Time comes from the
 * injected clock so expiry is testable.
 */
public class JdbcApprovals implements Approvals {
    /** PLANNED default until SH-10 sets the number (ADR-021). */
    public static final Duration TTL = Duration.ofMinutes(30);
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    private final JdbcClient jdbc;
    private final TransactionTemplate tx;
    private final ReceiptWriter receipts;
    private final Clock clock;

    public JdbcApprovals(JdbcClient jdbc, TransactionTemplate tx, ReceiptWriter receipts, Clock clock) {
        this.jdbc = jdbc;
        this.tx = tx;
        this.receipts = receipts;
        this.clock = clock;
    }

    @Override
    public boolean required(ActionContext c, boolean policyAskedForReview) {
        if (!c.full()) return false; // ADR-014: off/monitor never hold
        ActionType t = c.action().type();
        return policyAskedForReview || t == ActionType.BOOKING_CORRECTION || t == ActionType.CORPORATE_ACTION;
    }

    @Override
    public Optional<UUID> usable(ActionContext c) {
        return jdbc.sql("""
                        SELECT r.approval_id FROM ledger.approval_requests r
                        JOIN ledger.approval_decisions d ON d.ns = r.ns AND d.approval_id = r.approval_id AND d.decision = 'APPROVE'
                        WHERE r.ns = ? AND r.run_id = ? AND r.action_digest = ? AND r.expires_at > ?
                          AND NOT EXISTS (SELECT 1 FROM ledger.approval_consumptions u WHERE u.ns = r.ns AND u.approval_id = r.approval_id)
                        ORDER BY r.requested_at DESC LIMIT 1""")
                .params(c.ns(), c.runId(), ActionDigest.of(c.raw()), Timestamp.from(clock.instant()))
                .query(UUID.class).optional();
    }

    @Override
    public ObjectNode hold(ActionContext c, UUID policyDecisionId, String policyBundleHash) {
        Instant now = clock.instant();
        String digest = ActionDigest.of(c.raw());
        Optional<String> pending = jdbc.sql("""
                        SELECT r.receipt FROM ledger.approval_requests r
                        WHERE r.ns = ? AND r.run_id = ? AND r.action_digest = ? AND r.expires_at > ?
                          AND NOT EXISTS (SELECT 1 FROM ledger.approval_decisions d WHERE d.ns = r.ns AND d.approval_id = r.approval_id)
                        ORDER BY r.requested_at DESC LIMIT 1""")
                .params(c.ns(), c.runId(), digest, Timestamp.from(now)).query(String.class).optional();
        if (pending.isPresent()) return (ObjectNode) CanonicalJson.parse(pending.get()); // one queue entry per digest

        UUID approvalId = UUID.randomUUID();
        ObjectNode receipt = receipts.issueHeld(c, approvalId, policyDecisionId, policyBundleHash, now);
        ArrayNode versions = Contracts.MAPPER.createArrayNode();
        for (EvidenceValidator.Resolved r : c.evidence()) {
            versions.addObject().put("record_id", r.recordId()).put("version", r.version());
        }
        jdbc.sql("""
                        INSERT INTO ledger.approval_requests (ns, approval_id, run_id, action_id, break_id, action_digest,
                            evidence_versions, state_version, maker_id, requested_at, expires_at, receipt, held_action)
                        VALUES (?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?::jsonb)""")
                .params(c.ns(), approvalId, c.runId(), UUID.fromString(c.action().actionId()), c.brk().id(), digest,
                        versions.toString(), c.brk().stateVersion(), c.agentId(), Timestamp.from(now), Timestamp.from(now.plus(TTL)),
                        CanonicalJson.canonicalize(receipt), CanonicalJson.canonicalize(ActionDigest.bound(c.raw())))
                .update();
        return (ObjectNode) CanonicalJson.parse(CanonicalJson.canonicalize(receipt));
    }

    @Override
    public void consume(ActionContext c, UUID approvalId) {
        jdbc.sql("INSERT INTO ledger.approval_consumptions (ns, approval_id, action_id) VALUES (?, ?, ?)")
                .params(c.ns(), approvalId, UUID.fromString(c.action().actionId())).update();
    }

    /** The checker's decision (ADR-021): one per request, while PENDING and unexpired, digest-bound, checker ≠ maker. */
    /** Reviewer ids (ADR-014 Addendum C); the contract pattern and the DB CHECK say the same. */
    public static final String REVIEWER_PREFIX = "usr_";

    public ObjectNode decide(UUID ns, UUID approvalId, String body, CheckerKind kind) {
        JsonNode d;
        try {
            d = CanonicalJson.parse(body);
        } catch (RuntimeException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        // Identity before shape (ADR-014 Addendum C, review #98): a present checker that isn't a reviewer (usr_) is a
        // permission refusal, not a malformed body. A missing or non-text checker_id stays DOMAIN_INVALID (schema below).
        JsonNode checker = d.path("checker_id");
        if (checker.isTextual() && !checker.asText().startsWith(REVIEWER_PREFIX)) {
            throw new LedgerException(ErrorCode.PERMISSION_DENIED, "the checker must be a reviewer identity");
        }
        if (!SCHEMAS.validate("approvals/approval_decision.schema.json", d).isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not an approval_decision");
        }
        if (!approvalId.toString().equals(d.get("approval_id").asText())) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "approval_id differs from the path");
        }
        return Db.domain(() -> tx.execute(s -> {
            Instant now = clock.instant();
            Object[] req = jdbc.sql("SELECT maker_id, action_digest, expires_at FROM ledger.approval_requests WHERE ns = ? AND approval_id = ?")
                    .params(ns, approvalId)
                    .query((rs, i) -> new Object[] {rs.getString(1), rs.getString(2), rs.getTimestamp(3).toInstant()}).optional()
                    .orElseThrow(() -> new LedgerException(ErrorCode.PERMISSION_DENIED, "no such approval in this namespace"));
            boolean decided = jdbc.sql("SELECT 1 FROM ledger.approval_decisions WHERE ns = ? AND approval_id = ?")
                    .params(ns, approvalId).query(Integer.class).optional().isPresent();
            if (decided) throw new LedgerException(ErrorCode.APPROVAL_EXPIRED, "this approval was already decided");
            if (!now.isBefore((Instant) req[2])) throw new LedgerException(ErrorCode.APPROVAL_EXPIRED, "this approval expired");
            if (!req[1].equals(d.get("action_digest").asText())) {
                throw new LedgerException(ErrorCode.APPROVAL_EXPIRED, "the decision does not match the held action's digest");
            }
            if (req[0].equals(d.get("checker_id").asText())) {
                throw new LedgerException(ErrorCode.PERMISSION_DENIED, "the checker must differ from the maker");
            }
            // The PK (one decision per request) settles two concurrent checkers; the requests table is immutable, so
            // ledger_app can't lock its rows (FOR UPDATE needs UPDATE privilege) and doesn't need to.
            int inserted = jdbc.sql("""
                            INSERT INTO ledger.approval_decisions (ns, approval_id, checker_id, checker_kind, decision, reason_code, action_digest, decided_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (ns, approval_id) DO NOTHING""")
                    .params(ns, approvalId, d.get("checker_id").asText(), kind.name(), d.get("decision").asText(), d.get("reason_code").asText(),
                            req[1], Timestamp.from(now))
                    .update();
            if (inserted == 0) throw new LedgerException(ErrorCode.APPROVAL_EXPIRED, "this approval was already decided");
            return status(ns, approvalId, null);
        }));
    }

    /** get_approval_status output; with a run, the approval must belong to it (PERMISSION_DENIED otherwise, never 404). */
    public ObjectNode status(UUID ns, UUID approvalId, UUID runId) {
        Object[] row = jdbc.sql("""
                        SELECT r.run_id, r.action_digest, r.expires_at, d.decision,
                               EXISTS (SELECT 1 FROM ledger.approval_consumptions u WHERE u.ns = r.ns AND u.approval_id = r.approval_id)
                        FROM ledger.approval_requests r
                        LEFT JOIN ledger.approval_decisions d ON d.ns = r.ns AND d.approval_id = r.approval_id
                        WHERE r.ns = ? AND r.approval_id = ?""")
                .params(ns, approvalId)
                .query((rs, i) -> new Object[] {rs.getObject(1, UUID.class), rs.getString(2), rs.getTimestamp(3).toInstant(),
                        rs.getString(4), rs.getBoolean(5)})
                .optional()
                .filter(r -> runId == null || runId.equals(r[0]))
                .orElseThrow(() -> new LedgerException(ErrorCode.PERMISSION_DENIED, "no such approval for this run"));
        String decision = (String) row[3];
        boolean consumed = (Boolean) row[4];
        boolean expired = !consumed && !clock.instant().isBefore((Instant) row[2]);
        String status = "REJECT".equals(decision) ? "REJECTED" : expired ? "EXPIRED" : "APPROVE".equals(decision) ? "APPROVED" : "PENDING";
        return Contracts.MAPPER.createObjectNode().put("approval_id", approvalId.toString()).put("status", status)
                .put("action_digest", (String) row[1]);
    }
}
