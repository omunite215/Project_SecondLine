# Handoff: Kunal → Om · contract gaps from KG-04 (#57) and KG-05 (#55), for one SH contract card
Branches `kunal/KG-04-factory-b4-b8`, `kunal/KG-05-leakage-checks` · §5 §6 §9 §14 · ADR-016, ADR-017, ADR-015 · review #57 item 5

## What changed
- No contract has changed. The factory works around each gap below, and each needs a contract PR (VERSION bump) before KG-06 grades or any eval run starts.
- **ADR-016 / actions:**
  1. B5 `missing`: `booking_correction` needs an existing `trade_id`, so a missing trade has no post-trade action. It is escalate-only, which is an exception to "every golden scenario resolves to the domain.md delta". Needs an ADR-016 AMENDMENT or a `book_missing_trade` action.
  2. `adjustment` requires `trade_id`. A B4 FX revaluation has none.
  3. `state_delta` can't carry `rate_id` (ADR-016 B4 row: "rate_id recorded").
  4. There's no securities-shortfall reason code. B7 `securities` uses CASH_SHORTFALL with queue OPERATIONS.
  5. CLASSIFY's enum (TIMING / PARTIAL_SETTLEMENT / NO_BREAK) differs from `reason_code`, so KG-06 needs a mapping or the two need unifying.
- **Truth isolation (KG-05 waivers, printed on every `make leakage-check`):**
  6. `common.schema.json#/$defs/break_type` (B1–B8) sits in the unprivileged package, so `sl_contracts/_generated/common.py` ships the label enum to the agent image. Proposal: move it to `truth.schema.json#/$defs` (only privileged schemas use it).
  7. `manifest.schema.json`'s description names `truth_ref` / `break_type` in prose, which ends up in `manifest.py`'s docstring. Reword it ("no truth references or labels").
- **Reference data:**
  8. `world_bundle.reference_snapshot.source` has no `fed_h10`, so the bundle can't list the H.10 snapshot, and `reference_snapshots` stays `[]`. Pinned refs plus sha256 are in the split MANIFEST, and the refs alone in `run_manifest.source_snapshot_refs` (review #57 item 1).

## How to use it now
- `make leakage-check` prints `waived …` for items 6 and 7. Delete those `WAIVED` entries in `scripts/leakage.py` when the fix lands.
- `python3 -m pytest packages/scenario-factory -k review57` shows the pinned refs as recorded.

## Breaking?
- Items 6 and 7 are a major bump for anything importing `sl_contracts._generated.common.BreakType`. Nothing unprivileged does: `make leakage-check`'s import rule would catch it.

## What I need back
- One SH contract card covering items 1–8 (your call whether 1 is an amendment or a new action).
- OM-16: the runner refuses an eval run while any split MANIFEST has `injection_pack_status: "placeholder"`.
- Confirm item 8: add `fed_h10` to the source enum, or should the bundle not list reference snapshots at all?
