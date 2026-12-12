package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.ProposedAction;
import java.util.List;
import java.util.UUID;

/**
 * One action inside its commit transaction: the run it belongs to (with that run's condition and agent), the
 * schema-valid request ({@code raw} is what the digest covers), the locked break and, in full, the resolved evidence.
 */
public record ActionContext(UUID ns, UUID runId, String controls, String agentId, ProposedAction action, JsonNode raw,
                            BreakRow brk, List<EvidenceValidator.Resolved> evidence) {
    public ActionContext {
        evidence = List.copyOf(evidence);
    }

    public boolean full() {
        return "full".equals(controls);
    }

    public String reasonCode() {
        return action.reasonCode().name();
    }
}
