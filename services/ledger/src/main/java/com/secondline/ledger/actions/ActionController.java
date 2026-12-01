package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/**
 * POST /internal/v1/ns/{ns}/actions (ledger-internal.yaml; gateway realm only, OM-07). OM-08 D6: the gateway names its
 * policy decision (always) and the OPA bundle that made it (full only); a missing or malformed header is DOMAIN_INVALID.
 */
@RestController
public class ActionController {
    private static final Pattern SHA256_REF = Pattern.compile("^sha256:[0-9a-f]{64}$");
    private final ActionExecutor executor;

    public ActionController(ActionExecutor executor) {
        this.executor = executor;
    }

    @PostMapping("/internal/v1/ns/{ns}/actions")
    public ObjectNode execute(@PathVariable UUID ns, @RequestBody String body,
                              @RequestHeader(name = "X-Policy-Decision-Id", required = false) String decisionId,
                              @RequestHeader(name = "X-Policy-Bundle-Hash", required = false) String bundleHash) {
        UUID decision;
        try {
            decision = UUID.fromString(decisionId == null ? "" : decisionId);
        } catch (IllegalArgumentException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "X-Policy-Decision-Id must be a uuid");
        }
        if (bundleHash != null && !SHA256_REF.matcher(bundleHash).matches()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "X-Policy-Bundle-Hash must be a sha256 ref");
        }
        return executor.execute(ns, body, decision, bundleHash);
    }
}
