package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;

/**
 * Appends one §12 event inside the commit transaction (§8 step 6); OM-13's relay publishes it in seq order.
 * <p><b>Ordering contract (OM-13, review #99):</b> call {@link #append} only while holding the break's row lock
 * ({@code FOR UPDATE}, taken by ActionExecutor before any write). That lock serializes a break's commits, so a break's
 * outbox seq order is its commit order, which is the order the relay publishes under the break's Kafka key
 * {@code ns:aggregate_id}. (The append also follows the receipt, under ReceiptWriter's per-run lock.) A writer that
 * appends without the break lock could commit a lower seq after a higher one and reorder the break's events.
 */
public interface OutboxWriter {
    /** {@code envelope} is events/envelope.schema.json; its payload_hash is the sha256 of {@code payloadJcs}. */
    record Event(ObjectNode envelope, String payloadJcs) {}

    void append(ActionContext c, Event e);
}
