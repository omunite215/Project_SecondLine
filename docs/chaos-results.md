# Chaos and failure matrix results (OM-18)

Status: SIMULATED. These come from local fault injection: Testcontainers Postgres, Kafka and Toxiproxy, plus stubbed
services where noted. They show how this build behaves under each fault. They are not an SLA and make no claim
about production behaviour. To regenerate: `make test-chaos`.

- Generated: 2026-12-07 01:32 UTC at commit `0b81417`
- Host: Linux 6.18.58.1-microsoft-standard-WSL2, 8 logical CPUs, 5.8 GiB RAM visible
- Matrix: `tests/chaos/matrix.yaml` · §12 · REQ-012 · T-SWE-05 · SEC-08

| §12 row | Expected | Outcome | How a high-risk write behaves | Tests | Known gap |
|---|---|---|---|---|---|
| Restart between the financial DB commit and the outbox publish | recovery | **pass** | the commit and its outbox row are one transaction; a crash leaves the event pending, and the relay republishes it (at least once) | `T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything` (pass)<br>`OM_18_brokerOutageBuildsABacklogThatDrainsInOrderAfterRecovery` (pass)<br>`OM_18_linkCutAnywhereInAnActionIsAllOrNothingAndTheRetryHasOneEffect` (pass) |  |
| Duplicate publishing | recovery | **pass** | publishing never mutates financial state; a duplicate event keeps its event_id | `T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything` (pass) | consumer-side dedupe by event_id is the supervisor's (KG-11) |
| Consumer outage / backlog | recovery | **pass** | commits never wait on Kafka; the backlog stays pending and drains in order | `OM_18_brokerOutageBuildsABacklogThatDrainsInOrderAfterRecovery` (pass)<br>`OM_13_brokerDownLeavesEventsPending` (pass) | the supervisor's own consumer lag and catch-up (KG-11); here the broker is down, not the consumer |
| Delayed / reordered messages | recovery | **pass** | the relay publishes in commit order and stops a batch at the first failure, so nothing is reordered at the source | `OM_13_failedPublishStopsTheBatchKeepsOrderAndBacksOff` (pass)<br>`OM_13_publishesEveryCommittedEventInOrderAndStampsIt` (pass) | the consumer's tolerance of delayed or reordered events (KG-11) |
| Redis outage | denied | **pass** | Redis is advisory; a durable halt still blocks, otherwise RETRYABLE_UNAVAILABLE, and no write runs unbudgeted | `OM_12_unreachableRedisIsStoreUnavailable` (pass)<br>`OM_12_haltIsDurableFirstAndRedisFailureAsksForARetry` (pass)<br>`OM_12_aRedisRestartForgetsNoHalt` (pass) |  |
| OPA unavailable | denied | **pass** | in full, no OPA answer means no write (RETRYABLE_UNAVAILABLE), including when the policy context cannot be fetched | `OM_05_opaDownFailsClosed` (pass)<br>`OM_05_opaTimeoutOrGarbageIsRetryableUnavailable` (pass)<br>`OM_10_recentDecisionsUnavailableFailsClosedBeforeOpa` (pass) |  |
| Approval expiration | denied | **pass** | an expired approval never commits; a new hold is needed | `T_SEC_04_expiredApprovalNeverCommits` (pass) |  |
| Version race | denied | **pass** | a stale state version is STATE_CONFLICT; a halt racing a commit is decided by the database | `OM_08_staleStateVersionIsStateConflict` (pass)<br>`T_SEC_04_bumpedStateVersionIsStateConflict` (pass)<br>`T_SEC_07_haltRacingACommitIsDecidedByTheDatabase` (pass) |  |
| Model timeout | denied | **known gap** | a timed-out model proposes nothing, so nothing is written | none | owned by KG-08 (agent); not in this repo's Om tests |
| Concurrent duplicate submissions | recovery | **pass** | one effect per idempotency key; identical answers to every duplicate | `T_SWE_02_concurrentDuplicatesHaveOneEffect` (pass)<br>`OM_09_sameKeyOtherBreakConcurrentlyCommitsOnce` (pass) |  |
| Network partition | denied | **pass** | ledger↔Postgres cut at any byte is all-or-nothing, and a lost COMMIT ack is a typed 503 that the same-key retry replays once; gateway↔ledger down is RETRYABLE_UNAVAILABLE and says retry safely | `OM_18_dbUnreachableFailsClosedWithATypedRetryableError` (pass)<br>`OM_18_linkCutAnywhereInAnActionIsAllOrNothingAndTheRetryHasOneEffect` (pass)<br>`OM_05_ledgerDownOr5xxOrSlowIsRetryableUnavailable` (pass)<br>`OM_05_ledgerDownAfterAWriteIsLoggedAndSaysRetrySafelyNotNothingCommitted` (pass) | gateway↔ledger is tested against a stub ledger, not through Toxiproxy; OM_05_ledgerDownOr5xxOrSlowIsRetryableUnavailable is timing-sensitive (2 failures in 12 local runs, open follow-up) |
| Invalid tool schemas | denied | **pass** | DOMAIN_INVALID before routing, never echoing input; a ledger answer that fails its schema fails closed | `OM_05_schemaInvalidBodyIsDomainInvalidAndNotRouted` (pass)<br>`OM_05_schemaErrorsAreDomainInvalidAndNeverEchoInput` (pass)<br>`OM_05_ledgerOutputThatFailsItsSchemaFailsClosed` (pass) |  |
| Partial UI disconnection | recovery | **pass** | the console holds no authority; a dropped review stream resumes after Last-Event-ID | `OM_20_sseDeliversANewReceiptInUnderOneSecond` (pass) | the console's reconnect and polling fallback (OM-21) |
| Kill switch after a prior committed action | denied | **pass** | a halt blocks future writes at commit time and never undoes, reverses or hides an earlier commit | `T_SEC_07_aHaltNeverUndoesEarlierCommits` (pass)<br>`T_SEC_07_haltIsDurableAndTheFirstReasonIsKept` (pass)<br>`OM_12_requireActiveIsTheCommitTimeCheck` (pass) |  |

## Ledger ↔ Postgres link cut (Toxiproxy `limit_data`)

The link was cut after N bytes in each direction, swept across one ADJUSTMENT action. Each attempt was
checked to be all-or-nothing, then retried with the same idempotency key, which ended with exactly one
effect.

| Direction | A whole action fits in ≤ bytes | Rolled back | Committed, ack lost (503, then replayed) | Committed and acknowledged |
|---|---|---|---|---|
| upstream | 8800 | 22 | 0 | 50 |
| downstream | 2400 | 25 | 3 | 28 |

128 attempts, label SIMULATED.
