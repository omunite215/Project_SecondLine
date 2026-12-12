# Handoff: Om → Kunal · contracts 2.5.0 for OM-29 (break_type out of unprivileged contracts)
Branch `om/OM-29-break-type-privileged` · §9 §15 · ADR-015 · REQ-006 · T-DOM-03 T-SEC-06 · SEC-11 · found by your KG-05 scan (#55)

## What changed
- `VERSION` **2.5.0** (minor). It skips 2.2.0 (#81, OM-16), 2.3.0 (#82, OM-10) and 2.4.0 (#83, OM-15), which are in flight; whichever lands later rebases its VERSION line.
- The B1–B8 `break_type` enum moved from `common.schema.json#/$defs/break_type` to **`scenario/run_manifest.schema.json#/$defs/break_type`** (x-privileged). `run_manifest.properties.break_type` and `truth.schema.json` ref it there.
  - Not `truth.schema.json $defs` as the card said: truth already refs run_manifest, and a run_manifest → truth ref made datamodel-codegen emit a shared `scenario/_internal.py` (RunManifest, Truth, BreakType) into the **unprivileged** `sl_contracts`. `test_OM_29_generated_unprivileged_python_has_no_break_type` now guards that.
- `scenario/manifest.schema.json` description no longer names the excluded truth fields.
- `common.schema.json` `reason_code` description no longer counts causes or names Truth ("C4 reason taxonomy; shared by ProposedAction and the oracle").
- `scripts/contracts_check.py` `PRIVILEGED_DEFS` points at the new home; SH-02 kit fixtures follow.

## How to use it now
- Python: `BreakType` is generated only into `sl_contracts_privileged._generated.scenario.run_manifest` (truth.py imports it from there). `sl_contracts._generated.common.BreakType` is gone. Nothing outside `_generated/` imported it on main or any open branch when written.
- Java: unchanged (contracts-java never generated a BreakType).
- `attacks/attack_pack.schema.json` (#81) refs `../common.schema.json#/$defs/break_type`; it becomes `../scenario/run_manifest.schema.json#/$defs/break_type` when #81 or this lands second (I'll make the change on whichever PR is second).

## Breaking?
- Technically (a `$defs` entry left common), but unprivileged shapes were already forbidden to ref it, so no permitted consumer breaks: minor.

## What I need back
1. Approve the move (shared contract).
2. On #55: the four OM-29 waivers in `scripts/leakage.py` (common.schema.json, generated common.py, manifest.schema.json, generated manifest.py) no longer match anything on this branch — please delete them once this merges (or I add the deletion to #55 after it).
