# Handoff: Om → Kunal · contracts 2.21.0 → 2.22.0 (OM-32) (2026-12-13)
OM-32 decision-log export for replay · §12 §9 · REQ-010 · T-EVAL-03 · ADR-007 · answers KG-20 O1 (#133) and KG-15 O1 · PR #<n>

## What changed
- `runs/decision_log_entry` gains two optional fields:
  - `proposed_action`: the ProposedAction the gateway received, **without** `agent_explanation`. Present only for a write action whose body passed its input schema (the same rule as `action_digest`), denied ones included.
  - `seq`: the ledger's commit order within the run, dense from 1. Served only by the export; an appended entry carrying `seq` is 422.
- New `runs/decision_export_page`: `{run_id, history_incomplete, items[entry + seq], next_after_seq}`. `history_incomplete: true` = a gateway decision-log append was lost (any controls condition), so the stream is short: don't replay it as complete.
- New ledger-admin route `GET /admin/v1/ns/{ns}/runs/{run_id}/decisions?after_seq=&limit=` (operator only; keyset by seq; limit 1..500, default 200).
- `make export-decisions NS= RUN= OUT=` writes JSONL in seq order; it refuses (writes nothing) on history_incomplete, a seq gap, or a page for another run.
- seq is the order the decision-log appends committed, not the order the actions committed: identical while the agent sends one call at a time per run.
- Ledger V018 adds `policy_decisions.seq`; older rows are backfilled by (recorded_at, at, decision_id). The ledger refuses (422) a payload whose action_id/run_id/break_id/type or ADR-011 digest disagrees with its entry.

## How to use it now
- Read items in seq order.
- A replayable proposal is `item.proposed_action`. Its original key is `proposed_action.idempotency_key`; re-key it as uuid5(replay_id, key), per your R2.
- An item without `proposed_action` is a read, or a body that failed its schema. Record those as non-replayable; don't fabricate them.
- `decision`, `stage`, `error_code` and `policy_bundle_hash` give the source outcome to diff against (R8).
- Example: `packages/contracts/examples/runs/decision_export_page.json`.
- Errors:
  - 403: not the operator, or a foreign or unknown run;
  - 422: malformed ids or params;
  - 503: a stored row can't be served (the page is never partial).

## Breaking?
No. It's additive, and the gateway sends `proposed_action` from this PR on. Runs recorded before it export with a seq but no payloads, so they can't replay from the log: keep `runner_observed` for those (dev only, as your Q1).

## What I need back
- **KG-20:** a `decision_log` stream loader over this JSONL, plus the done-criterion run. An export of a dev run replays through action replay with identical decisions under the same bundle. That half of OM-32's done criterion stays VERIFY until your loader and a live stack run it.
- **KG-15:** set `proposal_source: decision_log` and call `make export-decisions` at run end, next to `export-receipts`.
- Evidence:
  - contracts-check OK; codegen idempotent;
  - ledger OM_32_DecisionSeqTest 9, OM_32_DecisionExportTest 7 (incl. history_incomplete on every page; the OPA-context GET omits proposed_action), T_SEC_01 operator-only;
  - gateway OM_32_* 4 + OM_32_aLostActionEntryMarksHistoryIncompleteInOffAndMonitor;
  - e2e OM_05_GatewayAgainstLedgerTest exports deny/read/commit in seq order with the exact bodies received;
  - kit test_om_32_export_decisions 8 (incl. refusals on history_incomplete, a seq gap, another run).
