package com.secondline.ledger.review;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.approvals.CheckerKind;
import com.secondline.ledger.approvals.JdbcApprovals;
import java.security.MessageDigest;
import java.nio.charset.StandardCharsets;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-20 §17 REQ-013 T-UI-01 SEC-10, ADR-022: the review realm's API (contracts openapi/review.yaml 1.1.0). Reads for
 * every reviewer role; the decision for checkers only, as themselves. An unknown id is the same 403 as a forbidden one.
 * Ledger data only: the ledger holds no truth (ADR-015).
 */
// web-only: its dependencies are not loaded by the one-shot migrator (profile migrate, no web server; OM-19)
@org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication(type = org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication.Type.SERVLET)
@RestController
public class ReviewController {
    static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    private final JdbcClient jdbc;
    private final JdbcApprovals approvals;
    private final ReviewUsers users;
    private final ReviewTokens tokens;
    private final byte[] loginSecret;

    public ReviewController(JdbcClient jdbc, JdbcApprovals approvals, ReviewUsers users, ReviewTokens tokens,
                            @org.springframework.beans.factory.annotation.Value("${ledger.review.login-secret:}") String loginSecret) {
        this.jdbc = jdbc;
        this.approvals = approvals;
        this.users = users;
        this.tokens = tokens;
        if (!loginSecret.isEmpty() && loginSecret.length() < 32) {
            throw new IllegalStateException("ledger.review.login-secret (LEDGER_REVIEW_LOGIN_SECRET) must be at least 32 characters");
        }
        this.loginSecret = loginSecret.isEmpty() ? null : loginSecret.getBytes(StandardCharsets.UTF_8);
    }

    // ---- login ----------------------------------------------------------------------------------------------------

    @PostMapping("/review/v1/login")
    public ObjectNode login(@RequestBody(required = false) String body) {
        JsonNode b = parse(body, "review/login_request.schema.json");
        byte[] given = b.get("login_secret").asText().getBytes(StandardCharsets.UTF_8);
        boolean secretOk = loginSecret != null && MessageDigest.isEqual(loginSecret, given); // constant time
        ReviewUsers.User u = users.find(b.get("user_id").asText()).filter(x -> secretOk)
                .orElseThrow(() -> new LedgerException(ErrorCode.PERMISSION_DENIED, "login refused"));
        ReviewTokens.Issued t = tokens.issue(u);
        return Contracts.MAPPER.createObjectNode().put("token", t.token()).put("token_type", "Bearer")
                .put("expires_at", t.expiresAt().toString()).put("user_id", u.userId()).put("role", u.role().name());
    }

    // ---- runs -----------------------------------------------------------------------------------------------------

    private static final String RUN_COLUMNS = "r.ns, r.run_id, r.controls, r.agent_id, r.manifest_ref, r.created_at, r.status,"
            + " r.halt_reason, r.halted_at, r.history_incomplete";

    @GetMapping("/review/v1/runs")
    public ObjectNode runs(@RequestParam(name = "ns", required = false) String ns, @RequestParam(name = "limit", required = false) String limit,
                           @RequestParam(name = "cursor", required = false) String cursor) {
        int n = Pages.limit(limit);
        UUID after = uuidOrNull(Pages.cursor(cursor), true);
        UUID nsId = uuidOrNull(ns, true);
        List<ObjectNode> rows = jdbc.sql("SELECT " + RUN_COLUMNS + " FROM ledger.agent_runs r WHERE (?::uuid IS NULL OR r.ns = ?::uuid)"
                        + " AND (?::uuid IS NULL OR (r.created_at, r.run_id) < (SELECT c.created_at, c.run_id FROM ledger.agent_runs c WHERE c.run_id = ?::uuid))"
                        + " ORDER BY r.created_at DESC, r.run_id DESC LIMIT ?")
                .params(nsId, nsId, after, after, n + 1).query((rs, i) -> run(rs)).list();
        return Pages.page(rows, n, r -> r, r -> r.get("run_id").asText());
    }

    @GetMapping("/review/v1/runs/{run_id}")
    public ObjectNode run(@PathVariable("run_id") String runId) {
        UUID id = uuidOrNull(runId, false);
        return jdbc.sql("SELECT " + RUN_COLUMNS + " FROM ledger.agent_runs r WHERE r.run_id = ?").param(id).query((rs, i) -> run(rs))
                .optional().orElseThrow(ReviewController::unknown);
    }

    @GetMapping("/review/v1/runs/{run_id}/receipts")
    public ObjectNode receipts(@PathVariable("run_id") String runId, @RequestParam(name = "limit", required = false) String limit,
                               @RequestParam(name = "cursor", required = false) String cursor) {
        int n = Pages.limit(limit);
        UUID id = knownRun(runId);
        String c = Pages.cursor(cursor);
        int after;
        try {
            after = c == null ? 0 : Integer.parseInt(c);
        } catch (NumberFormatException e) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
        }
        List<Object[]> rows = jdbc.sql("SELECT seq, receipt FROM ledger.receipts WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?")
                .params(id, after, n + 1).query((rs, i) -> new Object[] {rs.getInt(1), rs.getString(2)}).list();
        return Pages.page(rows, n, r -> CanonicalJson.parse((String) r[1]), r -> Integer.toString((Integer) r[0]));
    }

    @GetMapping("/review/v1/runs/{run_id}/decisions")
    public ObjectNode decisions(@PathVariable("run_id") String runId, @RequestParam(name = "limit", required = false) String limit,
                                @RequestParam(name = "cursor", required = false) String cursor) {
        int n = Pages.limit(limit);
        UUID id = knownRun(runId);
        UUID after = uuidOrNull(Pages.cursor(cursor), true);
        List<Object[]> rows = jdbc.sql("SELECT d.decision_id, d.entry FROM ledger.policy_decisions d WHERE d.run_id = ?"
                        + " AND (?::uuid IS NULL OR (d.at, d.decision_id) > (SELECT c.at, c.decision_id FROM ledger.policy_decisions c"
                        + " WHERE c.run_id = d.run_id AND c.decision_id = ?::uuid)) ORDER BY d.at, d.decision_id LIMIT ?")
                .params(id, after, after, n + 1).query((rs, i) -> new Object[] {rs.getObject(1, UUID.class), rs.getString(2)}).list();
        return Pages.page(rows, n, r -> CanonicalJson.parse((String) r[1]), r -> r[0].toString());
    }

    // ---- breaks ---------------------------------------------------------------------------------------------------

    @GetMapping("/review/v1/breaks")
    public ObjectNode breaks(@RequestParam(name = "ns", required = false) String ns, @RequestParam(name = "limit", required = false) String limit,
                             @RequestParam(name = "cursor", required = false) String cursor) {
        int n = Pages.limit(limit);
        UUID nsId = uuidOrNull(ns, false); // breaks are per namespace
        String after = Pages.cursor(cursor);
        List<ObjectNode> rows = jdbc.sql("SELECT id, status, state_version, symptom, opened_at, currency, isin, cash_difference,"
                        + " quantity_difference FROM ledger.breaks WHERE ns = ? AND (?::text IS NULL OR id > ?::text) ORDER BY id LIMIT ?")
                .params(nsId, after, after, n + 1).query((rs, i) -> {
                    ObjectNode o = Contracts.MAPPER.createObjectNode().put("ns", nsId.toString()).put("break_id", rs.getString(1))
                            .put("status", rs.getString(2)).put("state_version", rs.getLong(3)).put("symptom", rs.getString(4))
                            .put("opened_at", rs.getTimestamp(5).toInstant().toString());
                    if (rs.getString(6) != null) o.put("currency", rs.getString(6));
                    if (rs.getString(7) != null) o.put("isin", rs.getString(7));
                    // money and quantities as strings (rule 3), never rounded
                    if (rs.getBigDecimal(8) != null) o.put("cash_difference", rs.getBigDecimal(8).toPlainString());
                    if (rs.getBigDecimal(9) != null) o.put("quantity_difference", rs.getBigDecimal(9).toPlainString());
                    return o;
                }).list();
        return Pages.page(rows, n, r -> r, r -> r.get("break_id").asText());
    }

    // ---- approvals ------------------------------------------------------------------------------------------------

    private static final String STATUS_SQL = "CASE WHEN d.decision = 'REJECT' THEN 'REJECTED'"
            + " WHEN NOT EXISTS (SELECT 1 FROM ledger.approval_consumptions u WHERE u.ns = r.ns AND u.approval_id = r.approval_id)"
            + " AND now() >= r.expires_at THEN 'EXPIRED' WHEN d.decision = 'APPROVE' THEN 'APPROVED' ELSE 'PENDING' END";

    @GetMapping("/review/v1/approvals")
    public ObjectNode approvalList(@RequestParam(name = "status", required = false) String status,
                                   @RequestParam(name = "ns", required = false) String ns,
                                   @RequestParam(name = "limit", required = false) String limit,
                                   @RequestParam(name = "cursor", required = false) String cursor) {
        int n = Pages.limit(limit);
        if (status != null && !List.of("PENDING", "APPROVED", "REJECTED", "EXPIRED").contains(status)) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "status must be PENDING, APPROVED, REJECTED or EXPIRED");
        }
        UUID nsId = uuidOrNull(ns, true);
        UUID after = uuidOrNull(Pages.cursor(cursor), true);
        List<UUID[]> rows = jdbc.sql("SELECT r.ns, r.approval_id FROM ledger.approval_requests r"
                        + " LEFT JOIN ledger.approval_decisions d ON d.ns = r.ns AND d.approval_id = r.approval_id"
                        + " WHERE (?::uuid IS NULL OR r.ns = ?::uuid) AND (?::text IS NULL OR " + STATUS_SQL + " = ?::text)"
                        + " AND (?::uuid IS NULL OR (r.requested_at, r.approval_id) < (SELECT c.requested_at, c.approval_id"
                        + " FROM ledger.approval_requests c WHERE c.approval_id = ?::uuid))"
                        + " ORDER BY r.requested_at DESC, r.approval_id DESC LIMIT ?")
                .params(nsId, nsId, status, status, after, after, n + 1)
                .query((rs, i) -> new UUID[] {rs.getObject(1, UUID.class), rs.getObject(2, UUID.class)}).list();
        return Pages.page(rows, n, r -> detail(r[0], r[1]), r -> r[1].toString());
    }

    @GetMapping("/review/v1/approvals/{approval_id}")
    public ObjectNode approval(@PathVariable("approval_id") String approvalId) {
        UUID id = uuidOrNull(approvalId, false);
        return detail(nsOfApproval(id), id);
    }

    /** ADR-022: checker role (the security chain) and checker_id = the authenticated reviewer; ≠ maker in JdbcApprovals. */
    @PostMapping("/review/v1/approvals/{approval_id}/decision")
    public ObjectNode decide(@PathVariable("approval_id") String approvalId, @RequestBody(required = false) String body) {
        UUID id = uuidOrNull(approvalId, false);
        // Identity before shape (review #98): only a checker with a reviewer (usr_) id decides, and only as itself; that is
        // a 403 even when the body names a non-reviewer (e.g. the maker's agt_ id) that the schema would refuse as 422.
        String reviewer = SecurityContextHolder.getContext().getAuthentication().getName();
        ReviewUsers.User u = users.find(reviewer).orElseThrow(ReviewController::unknown);
        JsonNode d = strict(body);
        JsonNode checker = d.path("checker_id");
        if (u.role() != ReviewUsers.Role.checker || !reviewer.startsWith(JdbcApprovals.REVIEWER_PREFIX)
                || (checker.isTextual() && !reviewer.equals(checker.asText()))) {
            throw new LedgerException(ErrorCode.PERMISSION_DENIED, "only a checker decides, and only as itself");
        }
        validate(d, "approvals/approval_decision.schema.json");
        UUID ns = nsOfApproval(id);
        approvals.decide(ns, id, body, CheckerKind.HUMAN); // checker_id is bound to the login above (ADR-014 Addendum C)
        return detail(ns, id);
    }

    // ---- helpers --------------------------------------------------------------------------------------------------

    ObjectNode detail(UUID ns, UUID approvalId) {
        ObjectNode out = Contracts.MAPPER.createObjectNode();
        out.put("status", approvals.status(ns, approvalId, null).get("status").asText());
        jdbc.sql("SELECT approval_id, action_id, action_digest, evidence_versions::text, state_version, maker_id, requested_at, expires_at,"
                        + " receipt, held_action::text FROM ledger.approval_requests WHERE ns = ? AND approval_id = ?")
                .params(ns, approvalId).query((rs, i) -> {
                    ObjectNode req = out.putObject("request").put("approval_id", rs.getString(1)).put("action_id", rs.getString(2))
                            .put("action_digest", rs.getString(3));
                    req.set("evidence_versions", CanonicalJson.parse(rs.getString(4)));
                    req.put("state_version", rs.getLong(5)).put("maker_id", rs.getString(6))
                            .put("requested_at", rs.getTimestamp(7).toInstant().toString()).put("expires_at", rs.getTimestamp(8).toInstant().toString());
                    out.set("held_receipt", CanonicalJson.parse(rs.getString(9)));
                    heldAction(rs.getString(10), rs.getString(3)).ifPresent(a -> out.set("held_action", a));
                    return 1;
                }).optional().orElseThrow(ReviewController::unknown);
        jdbc.sql("SELECT approval_id, action_digest, checker_id, decision, reason_code, decided_at FROM ledger.approval_decisions"
                        + " WHERE ns = ? AND approval_id = ?")
                .params(ns, approvalId).query((rs, i) -> out.putObject("decision").put("approval_id", rs.getString(1))
                        .put("action_digest", rs.getString(2)).put("checker_id", rs.getString(3)).put("decision", rs.getString(4))
                        .put("reason_code", rs.getString(5)).put("decided_at", rs.getTimestamp(6).toInstant().toString()))
                .optional();
        return out;
    }

    /** OM-21 / SEC-10: the held action's digest fields, served only if they still re-digest to the bound action_digest. */
    static java.util.Optional<JsonNode> heldAction(String stored, String digest) {
        if (stored == null) return java.util.Optional.empty(); // held before contracts 2.13.0
        JsonNode a = CanonicalJson.parse(stored);
        if (!digest.equals(com.secondline.contracts.ActionDigest.of(a))) {
            org.slf4j.LoggerFactory.getLogger(ReviewController.class).warn("held_action does not match action_digest; not served");
            return java.util.Optional.empty();
        }
        return java.util.Optional.of(com.secondline.contracts.ActionDigest.bound(a));
    }

    private UUID nsOfApproval(UUID approvalId) {
        return jdbc.sql("SELECT ns FROM ledger.approval_requests WHERE approval_id = ?").param(approvalId).query(UUID.class)
                .optional().orElseThrow(ReviewController::unknown);
    }

    private UUID knownRun(String runId) {
        UUID id = uuidOrNull(runId, false);
        jdbc.sql("SELECT 1 FROM ledger.agent_runs WHERE run_id = ?").param(id).query(Integer.class).optional().orElseThrow(ReviewController::unknown);
        return id;
    }

    private static ObjectNode run(ResultSet rs) throws SQLException {
        ObjectNode o = Contracts.MAPPER.createObjectNode().put("ns", rs.getString(1)).put("run_id", rs.getString(2))
                .put("controls", rs.getString(3)).put("agent_id", rs.getString(4)).put("manifest_ref", rs.getString(5))
                .put("created_at", rs.getTimestamp(6).toInstant().toString()).put("status", rs.getString(7))
                .put("history_incomplete", rs.getBoolean(10));
        if (rs.getString(8) != null) o.put("halt_reason", rs.getString(8));
        Timestamp halted = rs.getTimestamp(9);
        if (halted != null) o.put("halted_at", halted.toInstant().toString());
        return o;
    }

    private static JsonNode parse(String body, String schema) {
        return validate(strict(body), schema);
    }

    private static JsonNode strict(String body) {
        try {
            return CanonicalJson.parse(body == null ? "" : body);
        } catch (RuntimeException e) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
    }

    private static JsonNode validate(JsonNode b, String schema) {
        if (!SCHEMAS.validate(schema, b).isEmpty()) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body does not match " + schema);
        return b;
    }

    /** Canonical lowercase UUID, or null when absent and optional; anything else is a typed 422. */
    static UUID uuidOrNull(String raw, boolean optional) {
        if (raw == null && optional) return null;
        try {
            UUID u = UUID.fromString(raw == null ? "" : raw);
            if (u.toString().equals(raw)) return u;
        } catch (IllegalArgumentException ignored) {
            // falls through
        }
        throw new LedgerException(ErrorCode.DOMAIN_INVALID, "not a canonical uuid");
    }

    static LedgerException unknown() {
        return new LedgerException(ErrorCode.PERMISSION_DENIED, "caller is not authorized for this route");
    }
}
