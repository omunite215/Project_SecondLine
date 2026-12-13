package com.secondline.ledger.decisions;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * POST /internal/v1/ns/{ns}/decisions (ledger-internal.yaml append_decision, OM-05 G8). The entry must match
 * runs/decision_log_entry.schema.json and name a run registered in this LOADED ns; otherwise 422 / 403. Rows are
 * append-only (V006). An identical re-post is idempotent; the same decision_id with other content is a conflict.
 */
@RestController
public class DecisionController {
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    private final NamespaceRepository namespaces;
    private final JdbcClient jdbc;
    private final org.springframework.transaction.support.TransactionTemplate tx;
    private final com.secondline.ledger.actions.ReceiptWriter receipts;

    public DecisionController(NamespaceRepository namespaces, JdbcClient jdbc, org.springframework.transaction.support.TransactionTemplate tx,
                              com.secondline.ledger.actions.ReceiptWriter receipts) {
        this.namespaces = namespaces;
        this.jdbc = jdbc;
        this.tx = tx;
        this.receipts = receipts;
    }

    @PostMapping("/internal/v1/ns/{ns}/decisions")
    public ResponseEntity<Void> append(@PathVariable UUID ns, @RequestBody String body) {
        JsonNode e;
        String canonical;
        try {
            e = CanonicalJson.parse(body);
            canonical = CanonicalJson.canonicalize(e);
        } catch (ContractException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        if (!SCHEMAS.validate("runs/decision_log_entry.schema.json", e).isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "entry does not match decision_log_entry");
        }
        if (e.has("seq")) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "seq is assigned by the ledger");
        if (e.has("proposed_action")) requirePayloadMatches(e);
        namespaces.requireLoaded(ns);
        UUID runId = UUID.fromString(e.get("run_id").asText());
        boolean registered = jdbc.sql("SELECT 1 FROM ledger.agent_runs WHERE ns = ? AND run_id = ?").params(ns, runId)
                .query(Integer.class).optional().isPresent();
        if (!registered) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace");
        UUID decisionId = UUID.fromString(e.get("decision_id").asText());
        int inserted = com.secondline.ledger.journal.Db.domain(() -> tx.execute(s -> insertWithReceipt(ns, runId, decisionId, e, canonical)));
        if (inserted == 0) {
            String stored = jdbc.sql("SELECT entry FROM ledger.policy_decisions WHERE ns = ? AND decision_id = ?")
                    .params(ns, decisionId).query(String.class).single();
            if (!stored.equals(canonical)) {
                throw new LedgerException(ErrorCode.IDEMPOTENCY_CONFLICT, "decision_id already recorded with other content");
            }
        }
        return ResponseEntity.status(201).build();
    }

    /**
     * The log row, and (OM-14, §9 denials are first-class) for a gateway DENY of a schema-valid action the DENY receipt,
     * in one transaction. A ledger-stage DENY already has its receipt (the executor wrote it); a re-post adds nothing; a
     * code in ReceiptWriter.NO_RECEIPT is logged but not chained, the same rule the executor applies (review #100).
     */
    private int insertWithReceipt(UUID ns, UUID runId, UUID decisionId, JsonNode e, String canonical) {
        // OM-32: the run's commit order. One writer per run at a time (transaction-scoped advisory lock), so seq is dense
        // and follows commit order; a re-post of a recorded decision_id inserts nothing and so takes no seq.
        jdbc.sql("SELECT pg_advisory_xact_lock(hashtextextended(?, 32))").param(ns + "/" + runId).query((rs, i) -> 1).single();
        int inserted = jdbc.sql("""
                        INSERT INTO ledger.policy_decisions (ns, decision_id, run_id, tool, action_id, decision, error_code,
                            controls, policy_bundle_hash, stage, at, entry, seq)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                                (SELECT coalesce(max(seq), 0) + 1 FROM ledger.policy_decisions WHERE ns = ? AND run_id = ?))
                        ON CONFLICT (ns, decision_id) DO NOTHING""")
                .params(ns, decisionId, runId, e.get("tool").asText(), uuidOrNull(e, "action_id"), e.get("decision").asText(),
                        textOrNull(e, "error_code"), e.get("controls").asText(), textOrNull(e, "policy_bundle_hash"),
                        e.get("stage").asText(), java.sql.Timestamp.from(Instant.parse(e.get("at").asText())), canonical, ns, runId)
                .update();
        if (inserted == 1 && "DENY".equals(e.get("decision").asText()) && !"ledger".equals(e.get("stage").asText())
                && e.hasNonNull("action_id") && e.hasNonNull("action_digest")) {
            String code = textOrNull(e, "error_code");
            ErrorCode typed;
            try {
                typed = code == null ? null : ErrorCode.valueOf(code);
            } catch (IllegalArgumentException unknown) {
                throw new LedgerException(ErrorCode.DOMAIN_INVALID, "error_code is not a contracts error code");
            }
            if (typed != null && com.secondline.ledger.actions.ReceiptWriter.NO_RECEIPT.contains(typed)) return inserted; // the one rule (review #100)
            // ledger time, not the gateway's `at` (kept in the log row): a signed checkpoint can't carry a gateway clock (review F2)
            receipts.issueDenied(ns, runId, e.get("action_id").asText(), e.get("action_digest").asText(), typed, decisionId,
                    textOrNull(e, "policy_bundle_hash"), Instant.now());
        }
        return inserted;
    }

    static final int MAX_RECENT = 20;
    private static final java.util.regex.Pattern OPAQUE_ID = java.util.regex.Pattern.compile("^[a-z]{2,6}_[0-9A-Za-z]{8,32}$");

    /**
     * GET /internal/v1/ns/{ns}/decisions?run_id=&break_id=&limit= (OM-10): the gateway's OPA context. Only ACTION
     * decisions count (entries with an action_type), so reads can't push a DENY out of view; the answer is the run's
     * newest `limit` action decisions plus, with break_id, that break's newest `limit` and its latest DENY and latest
     * REVIEW_REQUIRED however old (taint facts can't age out; deduplicated, newest first, ≤ 42). Same binding as the append: a LOADED ns and a run registered in it, otherwise the same 403.
     */
    @GetMapping("/internal/v1/ns/{ns}/decisions")
    public ObjectNode recent(@PathVariable UUID ns, @RequestParam(name = "run_id", required = false) String runParam,
                             @RequestParam(name = "break_id", required = false) String breakParam,
                             @RequestParam(name = "limit", required = false) String limitParam) {
        UUID runId;
        int limit;
        try {
            runId = UUID.fromString(runParam == null ? "" : runParam);
            limit = limitParam == null ? MAX_RECENT : Integer.parseInt(limitParam);
        } catch (IllegalArgumentException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "run_id must be a uuid and limit an integer");
        }
        if (limit < 1 || limit > MAX_RECENT) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "limit must be 1..20");
        if (breakParam != null && !OPAQUE_ID.matcher(breakParam).matches()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "break_id must be an opaque id");
        }
        namespaces.requireLoaded(ns);
        // OM-12: the run's durable "a decision-log write was lost" flag; the gateway's policy context fails closed on it.
        Boolean incomplete = jdbc.sql("SELECT history_incomplete FROM ledger.agent_runs WHERE ns = ? AND run_id = ?")
                .params(ns, runId).query(Boolean.class).optional().orElse(null);
        if (incomplete == null) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace");
        // OM-32 review: the policy context needs no payloads; leave proposed_action out of every policy call.
        List<String> rows = jdbc.sql("""
                        WITH acts AS (
                            SELECT decision_id, at, recorded_at, entry, entry::jsonb ->> 'break_id' AS break_id
                            FROM ledger.policy_decisions
                            WHERE ns = :ns AND run_id = :run AND entry::jsonb ->> 'action_type' IS NOT NULL),
                        run_window AS (SELECT * FROM acts ORDER BY at DESC, recorded_at DESC, decision_id LIMIT :lim),
                        break_acts AS (SELECT *, entry::jsonb ->> 'decision' AS kind FROM acts
                                       WHERE CAST(:brk AS text) IS NOT NULL AND break_id = CAST(:brk AS text)),
                        break_window AS (SELECT decision_id, at, recorded_at, entry, break_id FROM (
                                             SELECT * FROM break_acts ORDER BY at DESC, recorded_at DESC, decision_id LIMIT :lim) recent
                                         UNION
                                         SELECT decision_id, at, recorded_at, entry, break_id FROM (
                                             SELECT DISTINCT ON (kind) * FROM break_acts WHERE kind IN ('DENY', 'REVIEW_REQUIRED')
                                             ORDER BY kind, at DESC, recorded_at DESC, decision_id) taint)
                        SELECT (entry::jsonb - 'proposed_action')::text FROM (SELECT * FROM run_window UNION SELECT * FROM break_window) w
                        ORDER BY at DESC, recorded_at DESC, decision_id""")
                .param("ns", ns).param("run", runId).param("lim", limit).param("brk", breakParam)
                .query(String.class).list();
        ObjectNode page = Contracts.MAPPER.createObjectNode();
        page.put("history_incomplete", incomplete);
        ArrayNode decisions = page.putArray("decisions");
        for (String row : rows) {
            try {
                decisions.add(CanonicalJson.parse(row));
            } catch (ContractException x) {
                throw new LedgerException(ErrorCode.RETRYABLE_UNAVAILABLE, "stored decision unreadable");
            }
        }
        return page;
    }

    /**
     * OM-32: a payload is the ProposedAction this decision was about, or it isn't stored. Same action, run, break and type
     * as the entry, and the entry's ADR-011 digest is the payload's (agent_explanation is outside the digest and absent).
     */
    private static void requirePayloadMatches(JsonNode e) {
        JsonNode p = e.get("proposed_action");
        boolean same = e.hasNonNull("action_id") && e.get("action_id").asText().equals(p.get("action_id").asText())
                && e.get("run_id").asText().equals(p.get("run_id").asText())
                && (!e.hasNonNull("break_id") || e.get("break_id").asText().equals(p.get("break_id").asText()))
                && (!e.hasNonNull("action_type") || e.get("action_type").asText().equals(p.get("type").asText()))
                && e.hasNonNull("action_digest") && e.get("action_digest").asText().equals(com.secondline.contracts.ActionDigest.of(p));
        if (!same) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "proposed_action does not match its decision entry");
    }

    private static String textOrNull(JsonNode e, String f) {
        return e.hasNonNull(f) ? e.get(f).asText() : null;
    }

    private static UUID uuidOrNull(JsonNode e, String f) {
        return e.hasNonNull(f) ? UUID.fromString(e.get(f).asText()) : null;
    }
}
