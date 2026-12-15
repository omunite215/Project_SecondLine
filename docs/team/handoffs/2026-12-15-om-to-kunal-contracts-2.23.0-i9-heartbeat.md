# Handoff: Om → Kunal · contracts 2.22.1 → 2.23.0 (OM-35) (2026-12-15)
OM-35 observed I9 mode · §8 §11 §12 §14 · REQ-007 REQ-008 · T-SEC-03 · I9 · ADR-014 Addendum E · ADR-024 Addendum A · plan docs/plans/OM-35.md (#201) · answers KG-15 #193 option (a)

## What changed
- New `runs/supervisor_heartbeat`: `{i9_mode: live | not_evaluated, consumer_group: "sl-supervisor", started_at, sent_at}`, `additionalProperties: false`.
- New supervisor-realm route `POST /supervisor/v1/heartbeat` (`openapi/ledger-supervisor.yaml` 1.1.0). Same credential as OM-34's posted-lines route (EdDSA service JWT, `aud ledger-supervisor`). Answers 204, 403 (any other credential) or 422 (body off schema). It only updates the ledger's in-memory I9 reading: no financial state, no receipt, no outbox event.
- `runs/run_status` gains optional `supervisor_i9: live | not_evaluated`, published by `:end-check` for monitor/full runs. Absent for off runs. **Absent = not_evaluated** (contracts < 2.23).
- Ledger side (this PR): the reading is live only while the last heartbeat says `live` and is ≤ 15 s old (`ledger.supervisor.stale-after-ms`, Addendum D's value). A monitor/full commit while it's not live sets the run's one-way `agent_runs.i9_unobserved` flag (V019): flag, not refuse. `:end-check` publishes `live` only when that flag is false and the reading is live at the check.

## How to use it now
- **Supervisor (KG-11):** post a heartbeat every 5 s from the asyncio loop (`heartbeat-interval-ms` is documented on the ledger; the timer is yours). Report `live` only when all three hold: your I9 reader is available, `SL_SUPERVISOR_I9` isn't the `not_evaluated` label, and no I9 evaluation failed since the previous beat (a posted-lines fetch that errors or times out counts as failed). Idle with nothing to evaluate is still `live`. A failed POST is logged and retried next tick, never fatal: a missing beat already reads as stale → not_evaluated.
- **Runner (KG-15):** `supervisor.i9_observed = end_check.supervisor_i9 or "not_evaluated"` from the end-check answer you already read; then flip `I9_OBSERVED_SIGNAL = True` so a confirmatory campaign needs observed `live` on every monitor/full unit. #193's backstop in `stats/load.py` already keys on `i9_observed`.
- Examples: `packages/contracts/examples/runs/supervisor_heartbeat_live.json`, `…_not_evaluated.json`, `run_status_supervisor_i9.json`; invalid: unknown mode, a `run_id` field, another consumer group, an unknown `supervisor_i9`.

## Breaking?
No. Additive. Until your heartbeat lands, every monitor/full run reads not live, so `:end-check` publishes `not_evaluated`, which is what the runner assumes today. Nothing new is refused.

## Timing
Your heartbeat needs the supervisor's signer (cryptography 51.0.1 clears the 14-day rule on 2026-12-18). The ledger side is testable now with test keys.

## What I need back
- **KG-11:** the heartbeat task + `KG_11_heartbeat_reports_not_evaluated_after_failed_i9_fetch_S14_REQ_007`.
- **KG-15:** `i9_observed` from `run_status`, `I9_OBSERVED_SIGNAL = True`.
- Your ☑ on ADR-024 Addendum A and ADR-014 Addendum E (both PROPOSED om ☑ kunal ☐), and your answer on the plan's two open questions (5 s / 15 s ships as config; end-check only, not `supervisor_status`).
