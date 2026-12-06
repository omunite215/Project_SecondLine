package com.secondline.ledger.outbox;

import java.util.UUID;

/** One unpublished ledger.outbox_events row as the relay sends it (OM-13, §12). */
public record OutboxRecord(UUID ns, UUID eventId, long seq, String eventType, String runId, String envelope) {}
