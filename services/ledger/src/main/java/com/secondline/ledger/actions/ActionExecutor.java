package com.secondline.ledger.actions;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.Digests;
import com.secondline.contracts.ProposedAction;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ActionType;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.journal.Db;
import com.secondline.ledger.ns.NamespaceRepository;
import com.secondline.ledger.runs.RunState;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * OM-08 §8 steps 5–7 (golden rules 1, 7): executes an authorized ProposedAction in ONE transaction, or changes
 * nothing and throws a typed {@link LedgerException}.
 * <ol>
 *   <li>Strict JSON + proposed_action schema (C3: no server-derived fields) — DOMAIN_INVALID.</li>
 *   <li>Binding: the ns is LOADED, the run is registered in it (PERMISSION_DENIED) and active, read FOR SHARE so a
 *       racing halt is decided by the database (RUN_HALTED, T-SEC-07); the break is in this ns, locked FOR UPDATE.</li>
 *   <li>Structural in every condition (ADR-014): a RESOLVED/ESCALATED break takes no action (STATE_CONFLICT).</li>
 *   <li>Full only, first: idempotency (OM-09): a key that already committed this digest gets its stored receipt back,
 *       another digest IDEMPOTENCY_CONFLICT. Checked before the final-status / I7 checks, which its own commit fails.</li>
 *   <li>Full only: I7 expected_state_version (STATE_CONFLICT), I6 claimed cause, I3 evidence,
 *       the type's validator. Off/monitor skip them: "dangerous by design", disposable ns only.</li>
 *   <li>Full only, last: approval (OM-11, ADR-021). If policy asked for review, or the type always needs it (ADR-014),
 *       the action commits only on an APPROVED, unexpired, unused approval of its digest; else it is held (202).</li>
 *   <li>Handler (posts only through the journal services: I1 balance is enforced there and by the DB in every
 *       condition) → break status + state_version → ns version → receipt → outbox, all in the same transaction.</li>
 * </ol>
 */
@Component
public class ActionExecutor {
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    private final JdbcClient jdbc;
    private final TransactionTemplate tx;
    private final NamespaceRepository namespaces;
    private final RunState runs;
    private final Breaks breaks;
    private final EvidenceValidator evidence;
    private final ClassifyValidator classify;
    private final AdjustmentValidator adjustment;
    private final BookingCorrectionValidator correction;
    private final CorporateActionValidator corporateAction;
    private final IdempotencyGuard idempotency;
    private final Approvals approvals;
    private final ReceiptWriter receipts;
    private final OutboxWriter outbox;
    private final Map<ActionType, ActionHandler> handlers = new EnumMap<>(ActionType.class);
    private final com.secondline.ledger.supervisor.SupervisorHealth supervisor;
    private final com.secondline.ledger.supervisor.SupervisorI9 i9;

    /** OM-30: the commit was refused because no supervisor was watching; the refusal is counted after the rollback. */
    static final class SupervisorUnavailable extends LedgerException {
        SupervisorUnavailable(String reason) {
            super(ErrorCode.RETRYABLE_UNAVAILABLE, "no live supervisor: detective coverage unavailable, retry later (" + reason + ")");
        }
    }

    public ActionExecutor(JdbcClient jdbc, TransactionTemplate tx, NamespaceRepository namespaces, RunState runs, Breaks breaks,
                          EvidenceValidator evidence, ClassifyValidator classify, AdjustmentValidator adjustment,
                          BookingCorrectionValidator correction, CorporateActionValidator corporateAction,
                          IdempotencyGuard idempotency, Approvals approvals, ReceiptWriter receipts, OutboxWriter outbox,
                          AdjustmentHandler adjustmentHandler, BookingCorrectionHandler correctionHandler,
                          CorporateActionHandler corporateActionHandler,
                          com.secondline.ledger.supervisor.SupervisorHealth supervisor,
                          com.secondline.ledger.supervisor.SupervisorI9 i9) {
        this.supervisor = supervisor;
        this.i9 = i9;
        this.jdbc = jdbc;
        this.tx = tx;
        this.namespaces = namespaces;
        this.runs = runs;
        this.breaks = breaks;
        this.evidence = evidence;
        this.classify = classify;
        this.adjustment = adjustment;
        this.correction = correction;
        this.corporateAction = corporateAction;
        this.idempotency = idempotency;
        this.approvals = approvals;
        this.receipts = receipts;
        this.outbox = outbox;
        handlers.put(ActionType.ESCALATE, StatusOnlyHandlers.ESCALATE);
        handlers.put(ActionType.CLASSIFY, StatusOnlyHandlers.CLASSIFY);
        handlers.put(ActionType.ADJUSTMENT, adjustmentHandler);
        handlers.put(ActionType.BOOKING_CORRECTION, correctionHandler);
        handlers.put(ActionType.CORPORATE_ACTION, corporateActionHandler);
    }

    /** The answer: 200 + the EXECUTED receipt (or its idempotent replay), or 202 + the REVIEW_REQUIRED receipt (OM-11). */
    public record Outcome(int status, ObjectNode receipt) {}

    public ObjectNode execute(UUID ns, String body, UUID policyDecisionId, String policyBundleHash) {
        return execute(ns, body, policyDecisionId, policyBundleHash, false).receipt();
    }

    public Outcome execute(UUID ns, String body, UUID policyDecisionId, String policyBundleHash, boolean reviewRequested) {
        JsonNode raw;
        try {
            raw = CanonicalJson.parse(body);
        } catch (ContractException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        if (!SCHEMAS.validate("actions/proposed_action.schema.json", raw).isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not a proposed_action");
        }
        ProposedAction action;
        try {
            action = Contracts.MAPPER.treeToValue(raw, ProposedAction.class);
        } catch (JsonProcessingException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not a proposed_action");
        }
        UUID runId = UUID.fromString(action.runId());
        try {
            return Db.domain(() -> tx.execute(s -> commit(ns, runId, action, raw, policyDecisionId, policyBundleHash, reviewRequested)));
        } catch (SupervisorUnavailable unwatched) {
            countRefusal(ns, runId); // own statement: the refused transaction rolled back (RETRYABLE: no receipt)
            throw unwatched;
        } catch (LedgerException refused) {
            deny(ns, runId, action, raw, refused.code(), policyDecisionId, policyBundleHash);
            throw refused;
        }
    }

    private static final org.slf4j.Logger AUDIT = org.slf4j.LoggerFactory.getLogger("AUDIT");

    /**
     * OM-14 (§9 denials are first-class): the refused transaction rolled back; the DENY receipt goes on the run's chain
     * in a new one. Best effort: the agent's answer is the refusal either way; a lost denial receipt is audit-logged
     * (and KG-12 can cross-check the decision log).
     */
    private void deny(UUID ns, UUID runId, ProposedAction action, JsonNode raw, ErrorCode code, UUID policyDecisionId, String bundleHash) {
        if (ReceiptWriter.NO_RECEIPT.contains(code) || policyDecisionId == null) return;
        try {
            tx.executeWithoutResult(s -> {
                boolean registered = jdbc.sql("SELECT EXISTS (SELECT 1 FROM ledger.agent_runs WHERE ns = ? AND run_id = ?)")
                        .params(ns, runId).query(Boolean.class).single();
                if (registered) receipts.issueDenied(ns, runId, action.actionId(), com.secondline.contracts.ActionDigest.of(raw), code, policyDecisionId, bundleHash, Instant.now());
            });
        } catch (RuntimeException e) {
            AUDIT.error("deny receipt not written run_id={} action_id={} code={} ({})", runId, action.actionId(), code, e.getClass().getSimpleName());
        }
    }

    /**
     * OM-30 (ADR-014 Addendum D): monitor and full rely on the supervisor's detective invariants (I9–I12), so a write
     * there needs one watching. Unhealthy (no live consumer, or lag past the bound) ⇒ refuse (fail closed, not a halt:
     * the same action commits once it is back); the refusal is counted (supervisor_refusals), not flagged, because
     * nothing committed unwatched (review #126). No Kafka at all ⇒ nothing can watch, so the write proceeds and the run
     * is flagged supervisor_gap (the analysis excludes and counts it), as RunEndCheck flags a run whose events the
     * supervisor never consumed. Off has no detective layer by design.
     */
    private void requireSupervisor(UUID ns, UUID runId, String controls) {
        if ("off".equals(controls)) return;
        var reading = supervisor.current();
        switch (reading.state()) {
            case HEALTHY -> { }
            case NOT_CONFIGURED -> runs.markSupervisorGap(ns, runId); // inside the commit tx: kept with the commit
            case UNHEALTHY -> throw new SupervisorUnavailable(reading.reason());
        }
        // OM-35 (Addendum A): flag, not refuse; a cached read inside the commit tx, kept (or rolled back) with the commit
        if (!i9.live()) runs.markI9Unobserved(ns, runId);
    }

    private void countRefusal(UUID ns, UUID runId) {
        try {
            runs.countSupervisorRefusal(ns, runId);
        } catch (RuntimeException e) {
            AUDIT.error("supervisor refusal not counted run_id={} ({})", runId, e.getClass().getSimpleName());
        }
    }

    private Outcome commit(UUID ns, UUID runId, ProposedAction action, JsonNode raw, UUID policyDecisionId, String bundleHash,
                           boolean reviewRequested) {
        namespaces.requireLoaded(ns);
        String[] run = jdbc.sql("SELECT controls, agent_id FROM ledger.agent_runs WHERE ns = ? AND run_id = ?").params(ns, runId)
                .query((rs, i) -> new String[] {rs.getString(1), rs.getString(2)}).optional()
                .orElseThrow(() -> new LedgerException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace"));
        runs.requireActive(ns, runId);
        requireSupervisor(ns, runId, run[0]);
        BreakRow brk = breaks.lock(ns, action.breakId());
        ActionContext c = new ActionContext(ns, runId, run[0], run[1], action, raw, brk, List.of());
        if (c.full()) {
            // OM-09 before the final-status and I7 checks: a retry arrives after its own commit moved the break.
            Optional<ObjectNode> prior = idempotency.replay(c);
            if (prior.isPresent()) return new Outcome(200, prior.get());
        }
        if ("RESOLVED".equals(brk.status()) || "ESCALATED".equals(brk.status())) {
            throw new LedgerException(ErrorCode.STATE_CONFLICT, "the break is " + brk.status() + " and takes no further action");
        }
        if (c.full()) {
            if (action.expectedStateVersion() != brk.stateVersion()) {
                throw new LedgerException(ErrorCode.STATE_CONFLICT, "expected_state_version is not the break's current version");
            }
            CauseRules.check(action.type(), c.reasonCode(), brk);
            List<EvidenceValidator.Ref> refs = action.evidenceRefs().stream()
                    .map(r -> new EvidenceValidator.Ref(r.recordId(), Math.toIntExact(r.version()))).toList();
            // OM-37: ESCALATE is always allowed (I6), so its citations must resolve but no kinds are required.
            List<EvidenceValidator.Resolved> resolved = action.type() == ActionType.ESCALATE
                    ? evidence.checkEscalation(ns, brk.id(), c.reasonCode(), refs)
                    : evidence.check(ns, brk.id(), c.reasonCode(), refs);
            c = new ActionContext(ns, runId, run[0], run[1], action, raw, brk, resolved);
            validate(c);
        }
        // OM-11 (ADR-021): every check above passed; a review-required action commits only on a usable approval.
        Optional<UUID> approval = Optional.empty();
        if (approvals.required(c, reviewRequested)) {
            approval = approvals.usable(c);
            if (approval.isEmpty()) return new Outcome(202, approvals.hold(c, policyDecisionId, bundleHash));
        }
        ActionHandler handler = handlers.get(action.type());
        if (handler == null) {
            // Every ActionType has a handler; a future enum value without one fails closed.
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "this action type is not executable yet");
        }
        // OM-34 (ADR-024, I9): the entry trigger stamps every entry this handler posts with (run_id, action_id); action_id is
        // unique per run only. Transaction-local (is_local = true): ends with this commit or rollback, never leaks to the
        // pooled connection's next use.
        jdbc.sql("SELECT set_config('ledger.run_id', ?, true), set_config('ledger.action_id', ?, true)")
                .params(runId.toString(), action.actionId().toString()).query((rs, i) -> rs.getString(1)).single();
        ActionHandler.Result result = handler.apply(c);
        long breakVersion = brk.stateVersion() + 1;
        jdbc.sql("UPDATE ledger.breaks SET status = ?, state_version = ? WHERE ns = ? AND id = ?")
                .params(result.newStatus(), breakVersion, ns, brk.id()).update();
        long nsVersion = namespaces.bumpVersion(ns);
        Instant at = Instant.now();
        ObjectNode receipt = receipts.issue(c, result, approval.orElse(null), policyDecisionId, bundleHash, at);
        if (approval.isPresent()) approvals.consume(c, approval.get());
        if (c.full()) idempotency.remember(c, receipt);
        outbox.append(c, event(c, result, breakVersion, nsVersion, receipt, policyDecisionId));
        // The answer is the stored JCS form, so a replay (OM-09) is byte-identical to the first answer.
        return new Outcome(200, (ObjectNode) CanonicalJson.parse(CanonicalJson.canonicalize(receipt)));
    }

    private void validate(ActionContext c) {
        JsonNode p = c.action().parameters();
        switch (c.action().type()) {
            case CLASSIFY -> classify.validate(c.ns(), c.brk(), p, c.reasonCode());
            case ADJUSTMENT -> adjustment.validate(c.ns(), c.brk(), p, c.reasonCode(), c.evidence());
            case BOOKING_CORRECTION -> correction.validate(c.ns(), c.brk(), p, c.reasonCode(), c.evidence());
            case CORPORATE_ACTION -> corporateAction.validate(c.ns(), c.brk(), p);
            case ESCALATE -> { }
        }
    }

    /**
     * D7(b) (handoff 2026-12-02): the supervisor sees only the envelope, so the event type names the committed action.
     * These are the names KG-11 consumes; CLASSIFY NO_BREAK closes the break (B5 separate executions).
     */
    static String eventType(ActionType type, String newStatus) {
        return switch (type) {
            case ADJUSTMENT -> "ledger.adjustment_posted";
            case BOOKING_CORRECTION -> "ledger.booking_corrected";
            case CORPORATE_ACTION -> "ledger.corporate_action_applied";
            case CLASSIFY -> "RESOLVED".equals(newStatus) ? "ledger.break_closed" : "ledger.break_classified";
            case ESCALATE -> "ledger.break_escalated";
        };
    }

    /** D7(b): one §12 event per commit. The payload carries no agent text (agent_explanation is untrusted, C6). */
    private OutboxWriter.Event event(ActionContext c, ActionHandler.Result result, long breakVersion, long nsVersion,
                                     ObjectNode receipt, UUID policyDecisionId) {
        ObjectNode payload = Contracts.MAPPER.createObjectNode()
                .put("action_type", c.action().type().name())
                .put("break_id", c.brk().id())
                .put("break_status", result.newStatus())
                .put("break_state_version", breakVersion)
                .put("ns_state_version", nsVersion)
                .put("receipt_hash", receipt.get("receipt_hash").asText());
        if (result.ledgerTransactionId() != null) payload.put("ledger_transaction_id", result.ledgerTransactionId().toString());
        String payloadJcs = CanonicalJson.canonicalize(payload);

        String at = receipt.get("issued_at").asText();
        ObjectNode e = Contracts.MAPPER.createObjectNode()
                .put("event_id", UUID.randomUUID().toString())
                .put("run_id", c.runId().toString())
                .put("scenario_id", namespaces.scenarioId(c.ns()))
                .put("break_id", c.brk().id())
                .put("actor_id", c.agentId())
                .put("action_id", c.action().actionId())
                .put("event_type", eventType(c.action().type(), result.newStatus()))
                .put("schema_version", "1.0")
                .put("occurred_at", at)
                .put("committed_at", at)
                .put("aggregate_id", c.brk().id())
                .put("aggregate_version", breakVersion)
                .put("correlation_id", c.action().requestId())
                .put("causation_id", c.action().actionId())
                .put("policy_decision_id", policyDecisionId.toString())
                .put("payload_hash", Digests.sha256(payloadJcs.getBytes(StandardCharsets.UTF_8)));
        // Hashes of the citations the verifier accepted (record id + version), not of record content.
        ArrayNode hashes = e.putArray("evidence_hashes");
        for (EvidenceValidator.Resolved r : c.evidence()) {
            hashes.add(Digests.sha256Canonical(Contracts.MAPPER.createObjectNode().put("record_id", r.recordId()).put("version", r.version())));
        }
        if (result.ledgerTransactionId() != null) e.put("transaction_id", result.ledgerTransactionId().toString());
        e.put("redaction_class", "INTERNAL");
        return new OutboxWriter.Event(e, payloadJcs);
    }
}
