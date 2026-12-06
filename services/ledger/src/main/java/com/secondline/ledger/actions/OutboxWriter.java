package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;

/**
 * Appends one §12 event inside the commit transaction (§8 step 6); OM-13's relay publishes it in seq order.
 * <p><b>Ordering contract (OM-13):</b> call {@link #append} only after the run's receipt is issued
 * ({@code ReceiptWriter} takes the per-run advisory lock). That lock serializes a run's commits, so a run's outbox seq
 * order is its commit order, which is the order the relay publishes under the run's Kafka key. A writer that appends
 * without holding it could commit a lower seq after a higher one and reorder the run's events.
 */
public interface OutboxWriter {
    /** {@code envelope} is events/envelope.schema.json; its payload_hash is the sha256 of {@code payloadJcs}. */
    record Event(ObjectNode envelope, String payloadJcs) {}

    void append(ActionContext c, Event e);
}
