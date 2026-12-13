package com.secondline.gateway.client;

import java.time.Instant;
import java.util.UUID;

/**
 * runs/decision_log_entry.schema.json (G8): one gateway decision, including every deny and the stage it came from.
 * breakId / actionType (OM-10) are set only when the body carried contract-shaped values, else null (omitted).
 * actionDigest (OM-14, ADR-011) only for an action whose body passed its input schema: with it, the ledger issues the
 * DENY receipt of a gateway denial. requestId (OM-17, SH-06 decision h) joins the entry to the call's on-path sample.
 * proposedAction (OM-32, KG-20 R2): that same schema-valid body without agent_explanation, the stream a replay re-sends.
 */
public record DecisionLogEntry(
        UUID decisionId,
        UUID runId,
        UUID requestId,
        String tool,
        UUID actionId,
        String breakId,
        String actionType,
        String decision,
        String errorCode,
        String controls,
        String policyBundleHash,
        String actionDigest,
        com.fasterxml.jackson.databind.JsonNode proposedAction,
        String stage,
        Instant at) {}
