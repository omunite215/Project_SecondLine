package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/**
 * POST /internal/v1/ns/{ns}/actions (ledger-internal.yaml; gateway realm only, OM-07). OM-08 D6: the gateway names its
 * policy decision (always) and the OPA bundle that made it (full only); a missing or malformed header is DOMAIN_INVALID.
 * OM-11: {@code X-Policy-Decision: REVIEW_REQUIRED} asks the ledger to hold the action unless an approval matches (202).
 */
@RestController
public class ActionController {
    private static final Pattern SHA256_REF = Pattern.compile("^sha256:[0-9a-f]{64}$");
    private static final Pattern UUID_SHAPE = Pattern.compile("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$");
    private final ActionExecutor executor;
    private final org.springframework.beans.factory.ObjectProvider<io.micrometer.tracing.Tracer> tracer;

    /** Standalone wiring (tests): no tracer, no tags. */
    public ActionController(ActionExecutor executor) {
        this(executor, new org.springframework.beans.factory.support.StaticListableBeanFactory().getBeanProvider(io.micrometer.tracing.Tracer.class));
    }

    @org.springframework.beans.factory.annotation.Autowired
    public ActionController(ActionExecutor executor, org.springframework.beans.factory.ObjectProvider<io.micrometer.tracing.Tracer> tracer) {
        this.executor = executor;
        this.tracer = tracer;
    }

    @PostMapping("/internal/v1/ns/{ns}/actions")
    public ResponseEntity<ObjectNode> execute(@PathVariable UUID ns, @RequestBody String body,
                              @RequestHeader(name = "X-Policy-Decision-Id", required = false) String decisionId,
                              @RequestHeader(name = "X-Policy-Bundle-Hash", required = false) String bundleHash,
                              @RequestHeader(name = "X-Policy-Decision", required = false) String policyDecision) {
        UUID decision;
        try {
            decision = UUID.fromString(decisionId == null ? "" : decisionId);
        } catch (IllegalArgumentException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "X-Policy-Decision-Id must be a uuid");
        }
        if (bundleHash != null && !SHA256_REF.matcher(bundleHash).matches()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "X-Policy-Bundle-Hash must be a sha256 ref");
        }
        if (policyDecision != null && !"REVIEW_REQUIRED".equals(policyDecision)) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "X-Policy-Decision must be REVIEW_REQUIRED when present");
        }
        ActionExecutor.Outcome out = executor.execute(ns, body, decision, bundleHash, policyDecision != null);
        tag(body, out.receipt());
        return ResponseEntity.status(out.status()).body(out.receipt());
    }

    /**
     * OM-17 trace attributes: run_id (from the body the executor just accepted), action_id, tx_id, decision. Ids only,
     * and only UUID-shaped; FilteringSpanExporter drops anything else whoever sets it.
     */
    private void tag(String body, ObjectNode receipt) {
        io.micrometer.tracing.Tracer t = tracer.getIfAvailable();
        io.micrometer.tracing.Span span = t == null ? null : t.currentSpan();
        if (span == null || receipt == null) return;
        try {
            uuidTag(span, "run_id", com.secondline.contracts.CanonicalJson.parse(body).path("run_id").asText(""));
        } catch (RuntimeException ignored) {
            // the executor accepted this body; a tag is never worth an error
        }
        uuidTag(span, "action_id", receipt.path("action_id").asText(""));
        uuidTag(span, "tx_id", receipt.path("ledger_transaction_id").asText(""));
        String d = receipt.path("decision").asText("");
        if (d.equals("EXECUTED") || d.equals("REVIEW_REQUIRED")) span.tag("decision", d);
    }

    private static void uuidTag(io.micrometer.tracing.Span span, String key, String value) {
        if (UUID_SHAPE.matcher(value).matches()) span.tag(key, value);
    }
}
