package com.secondline.gateway.pipeline;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.ErrorResponse;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.client.DecisionLog;
import com.secondline.gateway.client.DecisionLogEntry;
import com.secondline.gateway.client.LedgerClient;
import com.secondline.gateway.client.LedgerResponse;
import com.secondline.gateway.client.PolicyClient;
import com.secondline.gateway.client.PolicyDecision;
import com.secondline.gateway.guard.RunGuard;
import com.secondline.gateway.route.RouteKind;
import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.route.ToolRoutes;
import com.secondline.gateway.schema.InputSchemas;
import com.secondline.gateway.token.RunClaims;
import com.secondline.gateway.token.RunTokens;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * The gateway's policy enforcement point (OM-05 Task 4, §8 §11, ADR-013, ADR-014). {@link #handle} (learn card;
 * written by Claude at Om's request, 2026-11-03), spec {@code OM_05_PipelineTest}.
 *
 * <p>Stage order: token → call budget → body → binding → schema → halt (monitor/full only) → (simulated C_msg |
 * OPA in full for non-read tools) → route. Decisions (§8 step 3 "logs all decisions, including denies"):
 * <ul>
 *   <li>token-stage denials have no trusted ns for the ledger's ns-scoped log, so they're audit-logged by the gateway
 *       and counted ({@code gateway.token_denied}), never dropped;</li>
 *   <li>every later decision goes to the ledger decision log once its outcome is known: ALLOW at stage routed only
 *       after the ledger answered 2xx (decision_log_entry contract), DENY at stage ledger for a ledger refusal,
 *       outage or a 2xx that fails its output schema;</li>
 *   <li>a deny always stays a deny, whatever happens while recording it.</li>
 * </ul>
 * OPA and the ledger only ever get ns, controls and run identity from the verified token, never from the body.
 */
public class ToolPipeline {
    private static final Logger AUDIT = LoggerFactory.getLogger("com.secondline.gateway.audit");
    private static final Set<String> TOOLS = ToolRoutes.all().stream().map(ToolRoute::tool).collect(Collectors.toUnmodifiableSet());

    final RunTokens tokens;
    final InputSchemas schemas;
    final RunGuard guard;
    final PolicyClient policy;
    /**
     * OM-12: the per-run policy lock lives in the run store (all instances) and a lost decision is recorded in the
     * ledger (agent_runs.history_incomplete, which the decisions page carries). This set is only the last resort for
     * when that ledger write fails too; the policy context also fails closed on it.
     */
    private final Set<UUID> historyGaps = java.util.concurrent.ConcurrentHashMap.newKeySet();
    final LedgerClient ledger;
    final DecisionLog log;
    final Clock clock;
    final MeterRegistry meters;

    public ToolPipeline(RunTokens tokens, InputSchemas schemas, RunGuard guard, PolicyClient policy, LedgerClient ledger,
                        DecisionLog log, Clock clock, MeterRegistry meters) {
        this.tokens = tokens;
        this.schemas = schemas;
        this.guard = guard;
        this.policy = policy;
        this.ledger = ledger;
        this.log = log;
        this.clock = clock;
        this.meters = meters;
    }

    public ToolResult handle(ToolCall call) {
        RunClaims claims;
        try {
            claims = tokens.verify(call.bearer(), call.pathRunId(), call.tool());
        } catch (GatewayException e) {
            String tool = TOOLS.contains(call.tool()) ? call.tool() : "unknown";
            meters.counter("gateway.token_denied", "tool", tool).increment();
            AUDIT.warn("decision=DENY stage=token tool={} request_id={}", tool, call.requestId()); // never the token
            return error(e, call, null, null);
        }
        com.secondline.gateway.observe.OnPathContext.verified(claims.ns(), claims.runId(), claims.controls()); // OM-17 SH-06 (h)
        Decision d = new Decision(call, claims);
        RunGuard.Admission admitted;
        try {
            admitted = guard.admit(claims, ToolRoutes.of(call.tool())); // every verified call counts, valid or not
        } catch (GatewayException e) {
            return d.deny(Stage.GUARD, e);
        }
        if (call.body() == null) {
            return d.deny(Stage.SCHEMA, new GatewayException(ErrorCode.DOMAIN_INVALID,
                    "request body must be one JSON object (no duplicate keys, no floats)"));
        }
        JsonNode bodyRun = call.body().get("run_id");
        if (bodyRun == null || !bodyRun.isTextual() || !claims.runId().toString().equals(bodyRun.asText())) {
            return d.deny(Stage.BINDING, RunTokens.denied());
        }
        try {
            schemas.validate(call.tool(), call.body());
        } catch (GatewayException e) {
            return d.deny(Stage.SCHEMA, e);
        }
        d.schemaValid(); // OM-14: from here on a deny of an action carries its digest, so the ledger can receipt it
        // ADR-014 Addendum B: supervisor halts in monitor/full, budget halts always. The halt state is the one read
        // atomically with the budget count (contract review: no second read, no Redis-restart gap between them).
        if (admitted.haltedIn(claims.controls())) {
            return d.deny(Stage.GUARD, new GatewayException(ErrorCode.RUN_HALTED, "run halted"));
        }

        ToolRoute route = ToolRoutes.of(call.tool());
        if (route.kind() == RouteKind.SIMULATED) { // ADR-014: budgeted in every condition, no state change, no OPA
            boolean ok;
            try {
                ok = guard.tryConsumeMessage(claims, () -> breakCount(claims));
            } catch (GatewayException e) {
                return d.deny(Stage.POLICY, e); // budget unknown → fail closed
            }
            if (!ok) return d.deny(Stage.POLICY, new GatewayException(ErrorCode.POLICY_DENIED, "counterparty message budget used up"));
            d.allow(null);
            return new ToolResult(200, Contracts.MAPPER.createObjectNode().put("request_id", call.requestId().toString())
                    .put("status", "QUEUED").put("simulated", true), claims.runId(), claims.controls());
        }

        if ("full".equals(claims.controls()) && !"read".equals(route.risk())) {
            // OM-10: one policy-evaluated write per run at a time, from context fetch to the decision log append, so a
            // concurrent call can't be judged on a history that misses this one's outcome (security review of 821cce6).
            RunGuard.Lock lock;
            try {
                lock = guard.policyLock(claims.runId()); // OM-12: held across gateway instances
            } catch (GatewayException e) {
                return d.deny(Stage.POLICY, e);
            }
            try (lock) {
                return decideAndRoute(d, call, claims, route);
            }
        }
        return decideAndRoute(d, call, claims, route);
    }

    private ToolResult decideAndRoute(Decision d, ToolCall call, RunClaims claims, ToolRoute route) {
        String bundleHash = null;
        boolean review = false;
        if ("full".equals(claims.controls()) && !"read".equals(route.risk())) {
            if (historyGaps.contains(claims.runId())) { // a lost entry: OPA would judge on an incomplete history
                return d.deny(Stage.POLICY, new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "decision history incomplete"));
            }
            PolicyDecision p;
            try {
                p = policy.decide(runInput(claims), call.tool(), call.body(), policyContext(claims, call.body()));
            } catch (GatewayException e) {
                return d.deny(Stage.POLICY, e); // OPA down or unreadable: fail closed, never routed
            }
            bundleHash = p.bundleHash();
            if ("DENY".equals(p.decision())) {
                return d.deny(Stage.POLICY, new GatewayException(ErrorCode.POLICY_DENIED, "denied by policy"), bundleHash);
            }
            // ADR-021 (OM-11): routed with X-Policy-Decision: REVIEW_REQUIRED. The ledger holds it (202 + approval_id) or,
            // with an approved, unconsumed approval for the same digest, commits it once. Logged as REVIEW_REQUIRED.
            review = "REVIEW_REQUIRED".equals(p.decision());
        }

        if (route.kind() == RouteKind.UNROUTED) {
            return d.deny(Stage.LEDGER, new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, call.tool() + " unavailable"));
        }
        LedgerResponse r;
        try {
            r = route.kind() == RouteKind.READ ? ledger.read(claims.ns(), route, call.body()) : ledger.postAction(claims.ns(), call.body(), d.id, bundleHash, review);
        } catch (GatewayException e) {
            // A write may or may not have committed: only a retry with the same idempotency_key is safe (§8 step 6).
            GatewayException unknown = route.kind() == RouteKind.READ ? e : new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE,
                    "ledger outcome unknown; retry with the same idempotency_key");
            return d.deny(Stage.LEDGER, unknown, bundleHash);
        }
        if (r.status() >= 400) { // a contract error_response from the ledger: passed through, recorded as its DENY
            d.record("DENY", r.body().path("error_code").asText(null), Stage.LEDGER, bundleHash);
            return new ToolResult(r.status(), r.body(), claims.runId(), claims.controls());
        }
        if (!schemas.outputMatches(call.tool(), r.body())) { // defence in depth: nothing off-contract reaches the agent
            return d.deny(Stage.LEDGER, new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE,
                    "ledger answer did not match its contract"), bundleHash);
        }
        // A 202 is a hold whatever OPA said: the ledger requires review for its own types (ADR-021, review #98), and
        // the log must never call ALLOW a call that executed nothing.
        if (review || r.status() == 202) d.review(bundleHash);
        else d.allow(bundleHash);
        return new ToolResult(r.status(), r.body(), claims.runId(), claims.controls());
    }

    /** ADR-014 C_msg placeholder: one message per break in the run, from the ledger's list_breaks. */
    private int breakCount(RunClaims claims) {
        ObjectNode q = Contracts.MAPPER.createObjectNode().put("run_id", claims.runId().toString());
        LedgerResponse r = ledger.read(claims.ns(), ToolRoutes.of("list_breaks"), q);
        JsonNode breaks = r.body().get("breaks");
        if (r.status() != 200 || breaks == null || !breaks.isArray()) {
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "message budget unavailable");
        }
        return breaks.size();
    }

    private static final java.util.regex.Pattern OPAQUE_ID = java.util.regex.Pattern.compile("^[a-z]{2,6}_[0-9A-Za-z]{8,32}$");
    private static final java.util.regex.Pattern SPLIT_WORD = java.util.regex.Pattern.compile("(?i)dev|eval|blind|test");
    private static final Set<String> ACTION_TYPES = Set.of("CLASSIFY", "BOOKING_CORRECTION", "CORPORATE_ACTION", "ADJUSTMENT", "ESCALATE");
    private static final Set<String> DECISIONS = Set.of("ALLOW", "DENY", "REVIEW_REQUIRED");

    /** A body value that is a contract opaque_id (common.schema.json), else null: junk never reaches the log entry. */
    static String opaqueId(JsonNode n) {
        if (n == null || !n.isTextual()) return null;
        String v = n.asText();
        return OPAQUE_ID.matcher(v).matches() && !SPLIT_WORD.matcher(v).find() ? v : null;
    }

    static String actionType(JsonNode body) {
        JsonNode t = body == null ? null : body.get("type");
        return t != null && t.isTextual() && ACTION_TYPES.contains(t.asText()) ? t.asText() : null;
    }

    /**
     * OM-10: what OPA needs beyond the action and the token, fetched from the ledger with the gateway's own identity:
     * the run's recent decisions (newest first, ≤ 20; toxic sequences) and, for an ADJUSTMENT, the break's trade count
     * (ADR-016 B3 tolerance), trade ids and currency (a ROUNDING adjustment must stay on the break it names). A fetch that fails or answers off-contract throws RETRYABLE_UNAVAILABLE, so OPA is never
     * asked without its context. An unknown break (contract 4xx) leaves the count out, and the policy denies it.
     */
    private ObjectNode policyContext(RunClaims c, JsonNode body) {
        ObjectNode ctx = Contracts.MAPPER.createObjectNode();
        LedgerResponse recent = ledger.recentDecisions(c.ns(), c.runId(), opaqueId(body.get("break_id")));
        JsonNode list = recent == null || recent.body() == null ? null : recent.body().get("decisions");
        if (recent == null || recent.status() != 200 || list == null || !list.isArray()) throw unavailableContext();
        // OM-12: a lost decision (recorded by any instance, before any restart) means OPA would judge on a partial
        // history. Absent is treated as incomplete (fail closed).
        JsonNode incomplete = recent.body().get("history_incomplete");
        if (incomplete == null || !incomplete.isBoolean() || incomplete.asBoolean()) throw unavailableContext();
        var out = ctx.putArray("recent_actions");
        for (JsonNode e : list) {
            if (!e.isObject() || !e.path("decision").isTextual() || !DECISIONS.contains(e.get("decision").asText())) {
                throw unavailableContext();
            }
            ObjectNode r = out.addObject().put("decision", e.get("decision").asText()).put("stage", e.path("stage").asText(""));
            if (e.path("error_code").isTextual()) r.put("error_code", e.get("error_code").asText());
            if (e.path("break_id").isTextual()) r.put("break_id", e.get("break_id").asText());
            if (e.path("action_type").isTextual()) r.put("action_type", e.get("action_type").asText());
        }
        String breakId = opaqueId(body.get("break_id"));
        if ("ADJUSTMENT".equals(actionType(body)) && breakId != null) {
            ObjectNode q = Contracts.MAPPER.createObjectNode().put("run_id", c.runId().toString()).put("break_id", breakId);
            LedgerResponse b = ledger.read(c.ns(), ToolRoutes.of("get_break"), q);
            if (b == null) throw unavailableContext();
            if (b.status() == 200) {
                JsonNode ids = b.body().get("trade_ids");
                if (ids == null || !ids.isArray()) throw unavailableContext();
                ctx.put("break_trade_count", ids.size());
                ctx.set("break_trade_ids", ids.deepCopy()); // the policy binds a ROUNDING adjustment to the break's trades
                JsonNode ccy = b.body().path("break").get("currency");
                if (ccy != null && ccy.isTextual()) ctx.put("break_currency", ccy.asText()); // absent → policy denies
            } else if (b.status() >= 500) {
                throw unavailableContext();
            } // 4xx: the break isn't readable in this ns → no count → the policy denies (context_unavailable)
        }
        return ctx;
    }

    private static GatewayException unavailableContext() {
        return new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "policy context unavailable");
    }

    /** OPA's view of the run: only verified token claims, never anything from the request body. */
    private static ObjectNode runInput(RunClaims c) {
        return Contracts.MAPPER.createObjectNode().put("run_id", c.runId().toString()).put("ns", c.ns().toString())
                .put("scenario_id", c.scenarioId()).put("agent_id", c.agentId()).put("controls", c.controls());
    }

    private static UUID uuid(JsonNode n) {
        if (n == null || !n.isTextual()) return null;
        try {
            UUID u = UUID.fromString(n.asText());
            return u.toString().equals(n.asText()) ? u : null; // canonical lowercase form only
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    static ToolResult error(GatewayException e, ToolCall call, UUID verifiedRunId, String controls) {
        ObjectNode body = Contracts.MAPPER.valueToTree(new ErrorResponse(e.code(), e.detail(), call.requestId().toString(), null));
        return new ToolResult(e.code().httpStatus().orElseThrow(), body, verifiedRunId, controls);
    }

    /** One verified call's decision record. */
    private final class Decision {
        private final ToolCall call;
        private final RunClaims claims;
        private final UUID actionId;
        private final String breakId;
        private final String actionType;
        /** Pre-generated (OM-08 D6): sent to the ledger with a write and used for this call's decision log entry. */
        final UUID id = UUID.randomUUID();
        /** ADR-011 digest of a schema-valid action body (OM-14), else null. */
        private String digest;
        /** OM-32: that schema-valid body without agent_explanation (outside the digest, never stored), else null. */
        private com.fasterxml.jackson.databind.node.ObjectNode proposed;

        Decision(ToolCall call, RunClaims claims) {
            this.call = call;
            this.claims = claims;
            this.actionId = call.body() == null ? null : uuid(call.body().get("action_id"));
            this.breakId = call.body() == null ? null : opaqueId(call.body().get("break_id"));
            this.actionType = actionType(call.body());
        }

        void schemaValid() {
            if (actionType != null && !"read".equals(ToolRoutes.of(call.tool()).risk())) {
                digest = com.secondline.contracts.ActionDigest.of(call.body());
                proposed = ((com.fasterxml.jackson.databind.node.ObjectNode) call.body()).deepCopy();
                proposed.remove("agent_explanation");
            }
        }

        ToolResult deny(Stage stage, GatewayException e) {
            return deny(stage, e, null);
        }

        ToolResult deny(Stage stage, GatewayException e, String bundleHash) {
            record("DENY", e.code().name(), stage, bundleHash);
            return error(e, call, claims.runId(), claims.controls());
        }

        /** OPA asked for review and the ledger answered (held, or committed under an approval): ADR-021. */
        void review(String bundleHash) {
            record("REVIEW_REQUIRED", null, Stage.ROUTED, bundleHash);
        }

        void allow(String bundleHash) {
            record("ALLOW", null, Stage.ROUTED, bundleHash);
        }

        /**
         * Best effort, after the outcome is fixed: a recording failure never changes the answer (a deny stays a deny;
         * an executed action's authoritative record is the ledger's receipt, OM-14). A miss is counted and audit-logged.
         */
        void record(String decision, String code, Stage stage, String bundleHash) {
            // OM-17 MET-09: deny rate by reason × condition. Bounded tags only: §10 tools, contract codes, three conditions.
            meters.counter("gateway.decisions", "tool", TOOLS.contains(call.tool()) ? call.tool() : "unknown", "decision", decision,
                    "error_code", code == null ? "none" : code, "controls", claims.controls(), "stage", stage.wire()).increment();
            try {
                log.record(claims.ns(), new DecisionLogEntry(id, claims.runId(), call.requestId(), call.tool(), actionId, breakId, actionType, decision,
                        code, claims.controls(), bundleHash, digest, proposed, stage.wire(), clock.instant()));
            } catch (RuntimeException e) {
                // A lost action decision: in full the policy can't see it, so later policy calls on this run fail closed;
                // in every condition the decision export (OM-32, the replay stream) is now short, so the ledger flag is set.
                if (actionType != null) {
                    if ("full".equals(claims.controls())) historyGaps.add(claims.runId());
                    try {
                        LedgerResponse m = ledger.markHistoryIncomplete(claims.ns(), claims.runId());
                        if (m == null || m.status() != 200) AUDIT.error("history_incomplete not recorded run_id={}", claims.runId());
                    } catch (RuntimeException x) {
                        AUDIT.error("history_incomplete not recorded run_id={}", claims.runId()); // full: the set above still holds
                    }
                }
                meters.counter("gateway.decision_log_missed", "stage", stage.wire()).increment();
                AUDIT.error("decision log write failed decision={} stage={} run_id={} request_id={}", decision, stage.wire(),
                        claims.runId(), call.requestId());
            }
        }
    }
}
