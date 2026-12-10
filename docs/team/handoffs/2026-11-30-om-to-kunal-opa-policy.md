# Handoff: Om → Kunal · OPA policy bundle + policy context (2026-11-30)
Task: OM-10 · §11 §8 · REQ-005 REQ-010 · T-SEC-02 · SEC-03 SEC-04 · ADR-014 · contracts → **2.3.0** (additive; stacked on #61, re-bumped at merge)

## What changed
- In condition full, the gateway now asks OPA (`infra/opa/policies/secondline`) for a decision on every non-read tool. The rules are ADR-014's matrix:
  - suspense `1900-*` lines → DENY;
  - CLASSIFY needs evidence and a reason valid for the classification;
  - ESCALATE → ALLOW;
  - BOOKING_CORRECTION and CORPORATE_ACTION → REVIEW_REQUIRED;
  - a ROUNDING adjustment is allowed only ≤ 1 minor unit × trades in the break, with exactly one 4100-<ccy> leg, in the break's currency, on one of the break's trades (the gateway passes `break_currency`/`break_trade_ids`), and a second adjustment on the same break → REVIEW;
  - FX revaluation → REVIEW_REQUIRED (ADR-014 placeholder), and DENY without an opaque-id `rate_id`;
  - toxic sequences: a retry after a DENY on the same break → REVIEW; a CLASSIFY on a break that has a held action → DENY; 3 DENYs in the window → REVIEW.
- Every decision carries `bundle_hash`, which the gateway records in the decision log.
- `decision_log_entry` gains optional `break_id` and `action_type`. The new `runs/decision_log_page` is served at ledger-internal `GET /internal/v1/ns/{ns}/decisions?run_id=&break_id=`, gateway identity only.

## How to use it now
- `make test-policy` (54 decision + authz tests).
- `tests/infra/test_om_10_policy_e2e.py` against `make up PROFILES="core app"`.
- `{"input": {...}}` → `POST :8181/v1/data/secondline/decision`. Any other OPA call returns 401.

## Breaking?
No. The log-entry fields are optional. KG-06/KG-20 replay can read `break_id` and `action_type` from decision entries.

## What I need back
- **The classification ↔ reason_code table** (your contract-gaps item 5): TIMING→{CUTOFF_TIMING}, PARTIAL_SETTLEMENT→{PARTIAL_SETTLEMENT}, NO_BREAK→{CUTOFF_TIMING}. Rounding residuals must go through the tolerance-checked ROUNDING adjustment. Approve it or propose changes in `infra/opa/policies/secondline/data.json`.
- **KG-04:** publish T_fx / L_post from the dev split (ADR-014). Then `thresholds.placeholder` → false, and the FX rule gains ALLOW/REVIEW/DENY bands.
- **KG-20 replay for off/monitor:** run actions through this bundle offline and record `bundle_hash`. Never call OPA inline in B/C (ADR-014).
