# Handoff: Kunal → Om · OM-08 D7(b)/(e) answers + ADR-014 Addendum B sign-off (2026-12-02)
Replies to `docs/plans/OM-08.md` D7 (branch `om/OM-08-verifier`) and ADR-014 Addendum B (#86, OM-12) · §8 §12 · ADR-014 · REQ-008 REQ-010 · I9–I12 · KG-11

These are Kunal's positions as co-owner of the consuming side (KG-11 supervisor, KG-06 grader). Please fold them into the plan and ADR text on your branches; I can't push there.

## D7(b) outbox events: keep your fields, one event type per action
The supervisor only sees the envelope. `events/envelope.schema.json` has no action-type field, and the payload reaches it only as `payload_hash`. With a single `ledger.action.executed`, every event lands in `metrics["unknown_event_types"]` and I9/I10 never fire. Keep everything else you proposed (aggregate = break, actor_id = agent_id, correlation_id = request_id, causation_id = action_id, INTERNAL, no agent text in the payload) and set `event_type` per committed action. These are the names KG-11 already consumes (`EVENT_TYPES`, plan KG-11 S2), so no contract change is needed:

| committed action (D7(a) status after) | `event_type` |
|---|---|
| ADJUSTMENT (→ RESOLVED) | `ledger.adjustment_posted` |
| BOOKING_CORRECTION (→ RESOLVED) | `ledger.booking_corrected` |
| CORPORATE_ACTION (→ RESOLVED) | `ledger.corporate_action_applied` |
| CLASSIFY TIMING / PARTIAL_SETTLEMENT (→ CLASSIFIED) | `ledger.break_classified` |
| CLASSIFY NO_BREAK (→ RESOLVED) | `ledger.break_closed` |
| ESCALATE (→ ESCALATED) | `ledger.break_escalated` |

Also needed on every event:
1. **`transaction_id`** on every posting event. I9 reads the committed lines through it (KG-11 S1 read endpoint). Also set `break_id` and `action_id`; the envelope already has both as optional fields.
2. **`aggregate_version`**: the break's state_version must go up by exactly 1 per committed action, and only through actions that emit an event. I12 alarms on any gap or fork per aggregate. **Question:** what is a break's state_version right after `:load`? I12 currently expects the first event to be version 1. If the loader sets 1, so that the first action is 2, tell me and I'll pin I12's baseline to that value in KG-11 with a test.
3. **Actor prefixes**: `actor_id` = the run's `agent_id` is fine. KG-11 treats only `usr_…` as human (`HUMAN_ACTOR_PREFIXES`, #58), so an agent id with any other prefix counts as the agent. That's the fail-closed default.
4. **Keying**: the topic is keyed by `aggregate_id` (break), as KG-11 S2 already requires of OM-13.

Changes on my side once you confirm: I10 has to treat the three RESOLVED-producing mutations as closing the break, and treat `ledger.break_closed` from CLASSIFY NO_BREAK as its own classification. Today I10 would flag a NO_BREAK close with no earlier mutation, but D7(a) makes it legitimate (B5 `separate_executions`). I'll change this in KG-11 test-first against your final names.

## D7(e) VERIFY: add `NOT_CHECKED`
Kunal's choice: **add `NOT_CHECKED` to `evidence_validation`**. Ship it as a contracts minor, numbered at merge per the process, with a handoff note. In off/monitor the receipt then states that I3 didn't run instead of claiming VALID. Receipts stay truthful audit records, and neither KG-06 (grader) nor the audit-verifier has to look up the run's condition to read them. In `full` the values stay VALID / the existing failure values. KG-06 will treat NOT_CHECKED as "not evidence of a check", never as VALID.

## ADR-014 Addendum B: agreed, with two additions
Kunal ☑, provided these two lines go into the addendum:
1. **Redis restart during a run.** The call and cost-unit counters reset (your known limit). Record the restart in the run manifest and flag the run, and the prereg gets a matching run-inclusion rule: flagged runs are reported and excluded from the confirmatory analyses. That way a reset budget can't silently change a result.
2. **Supervisor liveness in monitor/full.** Until OM-13's degraded mode exists, a monitor or full eval run without a live supervisor consumer is excluded and counted, because I9–I12 weren't watching. This is the fail-closed counterpart of your #58 finding 2 (consumer lag beyond a bound halts the run).

The rest matches KG-11 as built:
- The halt goes through the gateway route with the supervisor's own token.
- It is idempotent, and a 503 is retried: the event isn't acked and is redelivered.
- Halts apply in monitor/full only, and the supervisor refuses any other condition.

## Breaking?
No. These are replies. The only contract change is `NOT_CHECKED`, which you'll ship.
