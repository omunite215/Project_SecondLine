package com.secondline.gateway.client;

import java.time.Instant;
import java.util.UUID;

/**
 * runs/decision_log_entry.schema.json (G8): one gateway decision, including every deny and the stage it came from.
 * breakId / actionType (OM-10) are set only when the body carried contract-shaped values, else null (omitted).
 */
public record DecisionLogEntry(
        UUID decisionId,
        UUID runId,
        String tool,
        UUID actionId,
        String breakId,
        String actionType,
        String decision,
        String errorCode,
        String controls,
        String policyBundleHash,
        String stage,
        Instant at) {}
