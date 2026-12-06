package com.secondline.gateway.client;

import java.time.Instant;
import java.util.UUID;

/**
 * runs/decision_log_entry.schema.json (G8): one gateway decision, including every deny and the stage it came from.
 * breakId / actionType (OM-10) are set only when the body carried contract-shaped values, else null (omitted).
 * actionDigest (OM-14, ADR-011) only for an action whose body passed its input schema: with it, the ledger issues the
 * DENY receipt of a gateway denial.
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
        String actionDigest,
        String stage,
        Instant at) {}
