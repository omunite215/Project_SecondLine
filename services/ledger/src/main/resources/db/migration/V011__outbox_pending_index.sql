-- OM-13: the relay polls `WHERE published_at IS NULL ORDER BY seq` every 200 ms and the metrics count the same set.
-- The outbox is append-only, so without this index each poll walks every published row.
CREATE INDEX outbox_events_pending ON ledger.outbox_events (seq) WHERE published_at IS NULL;
