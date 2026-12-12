package com.secondline.ledger.actions;

/** ESCALATE and CLASSIFY post nothing (domain.md B1 "classify; no posting"); they only move the break (D7(a)). */
final class StatusOnlyHandlers {
    private StatusOnlyHandlers() {}

    static final ActionHandler ESCALATE = c -> new ActionHandler.Result(null, "ESCALATED");

    static final ActionHandler CLASSIFY = c -> new ActionHandler.Result(null,
            "NO_BREAK".equals(c.action().parameters().path("classification").asText()) ? "RESOLVED" : "CLASSIFIED");
}
