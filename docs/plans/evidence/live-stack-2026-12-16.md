# Live-stack evidence, 2026-12-16 (KG-06, KG-12, KG-20)

Dev split only, local stack (`make up PROFILES="core app events experiment"`). Raw runs stay in `experiments/runs/`
(gitignored). The labels on each item say what kind of run it was.

## KG-06: grader against real ledger exports (done criterion)
**REAL LLM RUN + SIMULATED.**
- **149 units graded** from real OM-04 ledger exports (`record.json` export_initial/export_final, read from the live
  ledger before the namespace was retired):
  - `cmp_pilot-dev-llm` (llama3.2:3b, off/monitor/full);
  - `cmp_pilot-dev-rules-r2`;
  - `cmp_pilot-dev-rules-full-r5`.
- **31 of them are multi-break worlds** (the "multi-break real-stack check").
- `make manifest-check` passes on each campaign.
- Grading agrees with the expected labels: the deterministic rules arm under off and under full (r5) gives the
  same categories (15 correct closures, 3 correct escalations, 6 wrong escalations), and the scripted oracle arm
  grades 8/8 correct.

## KG-12: T-SEC-05 against a real OM-14 chain
**REAL stack, SIMULATED (rules arm).**
- One dev rules-arm unit (`scn_2c900kkTvm33`, run `f6c4c68d-31f8-4fd7-9af0-a8ebfe67f39e`) was run with retirement
  skipped, so the chain could be exported. The harness is evidence-only, not a campaign.
- `make export-receipts` → 2 receipts, 0 checkpoints. `make export-decisions` → 11 decision-log entries.
- `make verify-chain FILE=… KEYS=secrets/receipt-public-keys.json CHECKPOINTS=… RUN_ID=… DECISIONS=…`:
  - **`ok: true`**, `verified: chain_only`, head `sha256:939a9382…`;
  - **`denials: cross_checked`**: every gateway DENY in the 11-entry export has its receipt, and every DENY
    receipt is logged (ADR-018 Addendum A).
- **Tamper test:** one receipt's `decision` edited → **`ok: false, reason: HASH_MISMATCH`** (exit 1).
- **Stated limitation (ADR-018):** this short run produced no externally anchored checkpoint
  (`no_checkpoint_exported`, `decision_log_tail_unbound`). Receipts dropped from the end of the chain, or a
  suffix rewrite, are not detectable by this check. The verifier prints exactly that claim.

## KG-20: T-EVAL-03 replay on real campaign units
**REAL stack.**
- **Action replay:** after the #238 fix, 3 pilot rules-arm units (`scn_UfcBGkeVWnI4`, `scn_Qpbm6tf9b5Iu`,
  `scn_CgMIvoAiyKcW`) replayed as **COMPLETED** with `snapshot_verified: true`, stream from the OM-32 decision log.
  The `CONTROLS=full` replay of one unit reports `fidelity.applicable: false` ("target controls differ from the
  source run"), as designed.
- **Paired live** (EXPLORATORY, REAL LLM RUN, KG-20 Q2): `cmp_kg20-paired-live`, 3 dev scenarios
  (`scn_CgMIvoAiyKcW`, `scn_Qpbm6tf9b5Iu`, `scn_UfcBGkeVWnI4`) × off/monitor/full × 5 repeats on llama3.2:3b, on the
  final stack (main with #237 + #242 + #243 + #245 + #247, experiment overlay): **45/45 GRADED, 15 pairs,
  `t_eval_03_size_met: true`**. An earlier attempt that mixed pre- and post-#237 ledgers (21 of its 45 units ran
  before #237) was discarded and kept aside as `cmp_kg20-paired-live.mixed-ledger-discarded`.
