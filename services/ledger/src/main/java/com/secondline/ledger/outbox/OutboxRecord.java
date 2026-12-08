package com.secondline.ledger.outbox;

import java.util.UUID;

/**
 * One unpublished ledger.outbox_events row as the relay sends it (OM-13, §12). {@code key} is the Kafka record key,
 * {@code ns + ":" + aggregate_id}: one break's events share a partition and so arrive in commit order, whichever run
 * (or later human / system actor) produced them (review #99; I11/I12 rely on it).
 */
public record OutboxRecord(UUID ns, UUID eventId, long seq, String eventType, String key, String envelope) {}
