# Handoff: Om → Kunal · `ledger.events` Kafka record (OM-13 → KG-11) (2026-12-06)
OM-13 · §12 · ADR-004 · REQ-008 · T-SWE-03 · no contracts change (the envelope stays spec §12's field list)

| part | value |
|---|---|
| topic | `ledger.events` |
| key | `ns + ":" + aggregate_id` (the break). Kafka orders per key, so one break's events arrive in commit order whichever run or actor produced them; I11/I12 rely on this (review #99, as #87 item 4 asked) |
| value | UTF-8 JCS of `events/envelope.schema.json`: exactly what `Event.from_envelope` reads in #58 |
| header `sl-ns` | the namespace UUID. **The envelope has no `ns`, and won't:** it stays spec §12's field list (SH-02), and envelope bytes stay identical across namespaces, which replay into a fresh ns needs (as ADR-015 Amendment 1 keeps ns out of the state hash). Your S8 Kafka adapter should pass this header's ns to `process()` / the halt port with the event; `events.py:63`'s `e.get("ns")` and the fixture that puts `ns` in the envelope (tests:51) need changing (Om's decision, review #99) |
| header `sl-event-type` | same as the envelope's `event_type`, so you can filter without parsing |

- **At-least-once.** A relay crash between the broker's ack and the stamp republishes the event. Dedupe by `event_id` (your `process()` already does). A publish that times out (or is interrupted) is retried, and the original send may still land: that is another duplicate, never a reordering (idempotent producer, one partition per key).
- **Order.** One active relay across ledger instances (advisory lock), events in `seq` order. A break's outbox rows are inserted after its `FOR UPDATE`, so per break, seq order is commit order. A failed publish stops the batch, so a later event never overtakes an earlier one. Ordering across breaks is not promised (different keys, possibly different partitions): I9's run-wide suspense check must not depend on cross-break order.
- **Poison rows.** The relay validates each envelope against `events/envelope.schema.json` and checks the row's `aggregate_id` equals the envelope's before sending. A row that fails is never sent and never skipped; it stalls the relay, counted like a failed publish (ERROR after 5 on one seq).
- **Degraded mode** (supervisor down): not built here. It's card OM-30 (PLANNED, owner Om). Until it lands, ADR-014 Addendum B's rule holds: a monitor or full eval run without a live supervisor consumer is excluded and counted.
- **Local run.** Use `make up PROFILES="core app events"` with `LEDGER_KAFKA_BOOTSTRAP=kafka:29092` in `.env`. When it's empty the relay is off and events wait in the outbox. The broker is reachable on `localhost:9092` from WSL.
- **Not yet.** There is no `traceparent` header (OM-17 adds tracing). The transaction-lines read endpoint your S1 asks for is still open; I'll add it in its own small PR.

Evidence:
- `OM_13_KafkaRelayTest.OM_13_eventsReachKafkaKeyedByBreakWithTheEnvelope` (real broker: key `ns:aggregate_id`, schema-valid value, `sl-ns` header, order);
- `OM_13_OutboxRelayTest.OM_13_oneBreaksEventsShareTheirKeyAcrossRuns`, `…schemaInvalidEnvelopeStallsTheRelayCountedAndNeverSkipped`, `…aggregateIdDisagreeingWithTheEnvelopeStalls`; `OM_13_KafkaPublisherRebuildTest`;
- `OM_13_OutboxRelayTest.T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything`.
