package com.secondline.gateway.guard;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.UUID;

/** The ledger's authoritative run state (ledger-internal runs routes, OM-12). Failures are GatewayExceptions. */
public interface DurableRuns {
    /** {@code body} is the ledger's run_status document. */
    record State(boolean halted, String reason, JsonNode body) {}

    State status(UUID ns, UUID run);

    State halt(UUID ns, UUID run, String reason, String invariant);
}
