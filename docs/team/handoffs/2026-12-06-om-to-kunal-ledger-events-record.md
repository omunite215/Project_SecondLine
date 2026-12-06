# Handoff: Om → Kunal · `ledger.events` Kafka record (OM-13 → KG-11) (2026-12-06)
OM-13 · §12 · ADR-004 · REQ-008 · T-SWE-03 · no contracts change (the envelope schema is unchanged)

| part | value |
|---|---|
| topic | `ledger.events` |
| key | the envelope's `run_id` (Kafka orders per key, so a run's events arrive in commit order) |
| value | UTF-8 JCS of `events/envelope.schema.json`: exactly what `Event.from_envelope` reads in #58 |
| header `sl-ns` | the namespace UUID. The envelope has none, and your halt port needs it (my #58 review: "halt port ns"). |
| header `sl-event-type` | same as the envelope's `event_type`, so you can filter without parsing |

- **At-least-once.** A relay crash between the broker's ack and the stamp republishes the event. Dedupe by `event_id` (your `process()` already does).
- **Order.** One active relay across ledger instances (advisory lock), events in `seq` order. A failed publish stops the batch, so a later event never overtakes an earlier one.
- **Local run.** Use `make up PROFILES="core app events"` with `LEDGER_KAFKA_BOOTSTRAP=kafka:29092` in `.env`. When it's empty the relay is off and events wait in the outbox. The broker is reachable on `localhost:9092` from WSL.
- **Not yet.** There is no `traceparent` header (OM-17 adds tracing). The transaction-lines read endpoint your S1 asks for is still open; I'll add it in its own small PR.

Evidence:
- `OM_13_KafkaRelayTest.OM_13_eventsReachKafkaKeyedByRunWithTheEnvelope` (real broker: key, schema-valid value, headers, order);
- `OM_13_OutboxRelayTest.T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything`.
