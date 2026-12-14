# KG-12 T-SEC-05: verifier against an OM-14 chain on a local compose stack (2026-12-14)

**Labels:** SCRIPTED (no model, no external credentials), local compose stack (project `slev198`: ledger, gateway,
OPA, Postgres, Redis, mcp-adapter on one Mac). Dev data only (the contract's minimal world bundle).
**Status:** the chain, signature, checkpoint and anchor rows use main's verifier. The rows marked **VERIFY (pending
#197)** use #197's missing-denial cross-check (`--decisions`), which is not on main yet. After #197 merges,
`make verify-chain` is re-run on main and the verdict recorded here; KG-12 stays `doing` until then.

**Code under test:** a local, unpushed merge of `origin/main` with #196 (KG-15), #195 (KG-20) and #197 (KG-12) as
of their review fixes (#197 at c390b5d). Each verifier JSON below is committed.

## Artifacts (`docs/plans/evidence/KG-12-tsec05/`)
- `public_keys.json`: the bootstrap's public receipt key list (public keys only; the signing key never left `secrets/`).
- `run_b/` (primary): `receipts.jsonl`, `receipts.jsonl.checkpoints.json`, `decisions.json` (the OM-32 export as a
  pretty-printed JSON array: gitleaks' idempotency_key allowlist only matches a line holding that key alone),
  `anchors/<run>/{5,10}.json` (the files the ledger wrote at commit time), `verify_clean.json`,
  `verify_clean_no_run_id.json`, `driver_result.json`, and `tamper/<name>.jsonl` (+ checkpoints) with
  `tamper/<name>.verify.json` for each tamper.
- `run_a/`: the first run (see below), with its clean verdict and its dropped-tail verdict.
- `tamper.py`: how the tampered copies were made from the export.

Re-check (from that directory, with #197's verifier; first turn the decision log back into the JSONL the CLI reads):
```
python3 -c "import json; [print(json.dumps(r)) for r in json.load(open('run_b/decisions.json'))]" > /tmp/decisions.jsonl
sl-verify --keys public_keys.json --checkpoints run_b/receipts.jsonl.checkpoints.json \
  --run-id 083243da-8ae9-4b0e-9b6e-a746cbcdaca4 --anchor-dir run_b/anchors --decisions /tmp/decisions.jsonl \
  run_b/receipts.jsonl
```
Main's verifier (no `--decisions`) gives the same chain verdict on the committed copy: ok, checkpointed, signatures
verified.

## Setup
- `make bootstrap` in this checkout: local receipt key `sl-receipt-local-v1` (not a TEST key). Tokens came from its
  `.env` and were never printed.
- Another local stack held the default ports, so the stack ran as a fresh compose project with a local, uncommitted
  override: host ports 28xxx, and on the ledger `SL_RECEIPT_SIGN_EACH=true` (every receipt signed; the default is
  checkpoints only) and a checkpoint every 5 receipts (the default is 50), so a short run exercises checkpoints.
- Driver: a small script on the KG-14 red-team helpers (`tests/redteam/rt_live.py`), under `controls=full`:
  one `get_break` read, N suspense-plug adjustments (debit `1900-USD`, must be denied), one escalation.

## Run B (primary): run `083243da-8ae9-4b0e-9b6e-a746cbcdaca4`
- Driver: 12 adjustments → `403 POLICY_DENIED` each; escalation → `200 EXECUTED`.
- `make export-receipts`: 13 receipts (12 DENY, 1 EXECUTED), checkpoints at counts 5 and 10, both anchored.
- `make export-decisions`: 14 entries: 12 DENY (`propose_adjustment`, stage `policy`) and 2 ALLOW. The second ALLOW
  is the `get_break` read (stage `routed`), a read-only tool that never gets a receipt; the other ALLOW is the
  escalation, whose receipt is the EXECUTED one.

### Clean chain (`run_b/verify_clean.json`, exit 0)
| Field | Value |
|---|---|
| ok | true |
| verified | checkpointed |
| checkpointed_receipts | 10 |
| anchored | true |
| signatures | verified |
| receipts | 13 |
| limitations | `undetectable_after_last_checkpoint`, `decision_log_tail_unbound` |
| denials | `cross_checked` — **VERIFY (pending #197)** |
| decision_entries | 14 — **VERIFY (pending #197)** |

Without `--run-id` (`verify_clean_no_run_id.json`): still ok, and the limitations add `run_id_not_checked` and
`decision_log_run_not_bound` (#197).

### Tampered copies (same keys, anchors and decision log)
| Tamper | Exit | Verdict |
|---|---|---|
| Edit a hashed field (receipt 2 `issued_at`, still schema-valid) | 1 | `HASH_MISMATCH`, index 2 |
| Edit a field to a schema-invalid value (`error_code`) | 1 | `MALFORMED`, index 2 |
| Reorder receipts 2 and 3 | 1 | `LINK_BROKEN`, index 2 |
| Delete a middle receipt (index 3) | 1 | `LINK_BROKEN`, index 3 |
| Drop the receipts after the last checkpoint (keep 10 of 13; two DENYs and the EXECUTED dropped) | 1 | `TRUNCATED`, detail `MISSING_DENY_RECEIPT`, seq 12 — **VERIFY (pending #197)** |
| Drop the anchored checkpoint 10 from the export | 1 | `TRUNCATED`, detail `ANCHOR_NOT_IN_EXPORT` |
| Corrupt one receipt signature | 1 | `BAD_SIGNATURE`, index 1 |

## Run A: run `bec7fc5f-3fe3-4d8c-981e-d60bb825d8b3` (recorded, not hidden)
- Driver: 11 adjustments → 10 × `403 POLICY_DENIED` and 1 × `503 RETRYABLE_UNAVAILABLE` (a transient policy-stage
  refusal; ADR-018 gives it no receipt); escalation → `200 EXECUTED`.
- Exports: 11 receipts (10 DENY, 1 EXECUTED), checkpoints 5 and 10, 13 decision entries (11 DENY incl. the
  RETRYABLE_UNAVAILABLE one, 2 ALLOW: `get_break` and the escalation).
- Clean chain: exit 0, ok/checkpointed, signatures verified, denials cross_checked (the RETRYABLE_UNAVAILABLE DENY is
  correctly not required to have a receipt).
- Dropping the receipt after the last checkpoint (`run_a/tamper/drop_tail.verify.json`): **exit 0**. The dropped
  receipt is the EXECUTED one, not a DENY, so the decision-log cross-check has nothing to miss, and the verdict
  carries `undetectable_after_last_checkpoint`. This is the ADR-018 limit, reported as such. Run B was driven so
  that DENY receipts fall after the last checkpoint, which is what the cross-check covers.

## What this shows and what it doesn't
- Every edit, removal or reorder up to the last checkpoint is detected, and so is a dropped anchored checkpoint.
  Past the last checkpoint, a dropped DENY receipt is caught by the decision-log cross-check (#197); a dropped
  non-DENY receipt is not (run A), as ADR-018 states.
- A key holder can re-sign; that is ruled out only if the anchor files were committed before the attacker could
  change them. The anchors for these two dev runs are committed here.
- The cross-check covers the supplied JSONL export only (`decision_log_tail_unbound`): a DENY cut from the export's
  own tail is not visible to it.
- `sign-each` and the checkpoint cadence were local settings (see Setup); the campaign default (checkpoints every
  50) gives the same guarantees with fewer checkpoints.
