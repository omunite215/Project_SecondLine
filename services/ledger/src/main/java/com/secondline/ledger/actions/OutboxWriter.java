package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;

/** Appends one §12 event inside the commit transaction (§8 step 6); OM-13's relay publishes it. */
public interface OutboxWriter {
    /** {@code envelope} is events/envelope.schema.json; its payload_hash is the sha256 of {@code payloadJcs}. */
    record Event(ObjectNode envelope, String payloadJcs) {}

    void append(ActionContext c, Event e);
}
