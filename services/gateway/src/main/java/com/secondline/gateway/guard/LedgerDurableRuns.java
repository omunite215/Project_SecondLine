package com.secondline.gateway.guard;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.client.LedgerClient;
import com.secondline.gateway.client.LedgerResponse;
import java.util.UUID;

/** {@link DurableRuns} over the ledger-internal runs routes. Anything off-contract is RETRYABLE_UNAVAILABLE. */
public final class LedgerDurableRuns implements DurableRuns {
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    private final LedgerClient ledger;

    public LedgerDurableRuns(LedgerClient ledger) {
        this.ledger = ledger;
    }

    @Override
    public State status(UUID ns, UUID run) {
        return state(ledger.runStatus(ns, run), run);
    }

    @Override
    public State halt(UUID ns, UUID run, String reason, String invariant) {
        var body = Contracts.MAPPER.createObjectNode().put("reason", reason);
        if (invariant != null) body.put("invariant", invariant);
        return state(ledger.haltRun(ns, run, body), run);
    }

    /** Fail closed on anything off-contract, including an answer about another run (contract review). */
    private static State state(LedgerResponse r, UUID run) {
        if (r == null) throw unavailable();
        if (r.status() == 403) throw new GatewayException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace");
        JsonNode b = r.body();
        if (r.status() != 200 || b == null || !SCHEMAS.validate("runs/run_status.schema.json", b).isEmpty()
                || !run.toString().equals(b.get("run_id").asText())) {
            throw unavailable();
        }
        java.time.Instant created;
        try {
            created = java.time.Instant.parse(b.get("created_at").asText());
        } catch (java.time.format.DateTimeParseException e) {
            throw unavailable();
        }
        boolean halted = "HALTED".equals(b.get("status").asText());
        return new State(halted, halted ? b.get("halt_reason").asText() : null, created, b);
    }

    private static GatewayException unavailable() {
        return new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "run state unavailable");
    }
}
