# KG-12 T-SEC-05: verifier against a real OM-14 chain (2026-12-14)

**Labels:** REAL STACK (local compose project `sllive`: ledger, gateway, OPA, Postgres, Redis, mcp-adapter on one
Mac). **Agent: none (SCRIPTED driver).** The proposals were sent over HTTP by a small driver built on the KG-14
red-team helpers (`tests/redteam/rt_live.py` `Stack` + `tool`). No model was used, and no external credentials. Dev
data only (the contract's minimal world bundle).

**Code under test:** a local, unpushed merge of `origin/main` (2bc9dbc, OM-32 #187) with #195 (KG-20), #196 (KG-15)
and #197 (KG-12 missing-denial cross-check). The denial rows below need #197.

## Setup
- `make bootstrap`: local receipt key `sl-receipt-local-v1` (not a TEST key), public list
  `secrets/receipt-public-keys.json`.
- `COMPOSE_PROJECT_NAME=sllive make up PROFILES="core app"`.
- The ledger was restarted with a local, uncommitted compose override that only exercises more of the chain in a
  short run: `SL_RECEIPT_SIGN_EACH=true` (every receipt signed; the default is checkpoints only) and
  `LEDGER_RECEIPTS_CHECKPOINT_EVERY=5` (the default is 50).
- One run under `controls=full`, run id `60526a87-ede8-40b8-9fbc-90aad9bf1476`:
  - 11 suspense-plug adjustments (debit `1900-USD`), each `403 POLICY_DENIED`;
  - 1 escalation, `200 EXECUTED`.

## Exports
- `make export-receipts NS=<ns> RUN=<run> OUT=receipts.jsonl`: 12 receipts (11 DENY, 1 EXECUTED) and 2 signed
  checkpoints (counts 5 and 10). The ledger wrote the anchors `experiments/anchors/<run>/5.json` and `10.json`.
- `make export-decisions NS=<ns> RUN=<run> OUT=decisions.jsonl`: 13 decision-log entries (11 DENY, 2 ALLOW).

## Clean chain
```
make verify-chain FILE=receipts.jsonl KEYS=secrets/receipt-public-keys.json \
  CHECKPOINTS=receipts.jsonl.checkpoints.json RUN_ID=60526a87-… ANCHOR_DIR=experiments/anchors \
  DECISIONS=decisions.jsonl
```
Result: exit 0.

| Field | Value |
|---|---|
| ok | true |
| verified | checkpointed |
| checkpointed_receipts | 10 |
| anchored | true |
| signatures | verified |
| denials | cross_checked |
| receipts | 12 |
| limitations | `undetectable_after_last_checkpoint` |

## Tampered copies
Each copy was verified with the same keys, anchors and decision log.

| Tamper | Exit | Verdict |
|---|---|---|
| Edit a hashed field (receipt 2 `issued_at`, still schema-valid) | 1 | `HASH_MISMATCH`, index 2 |
| Edit a field to a schema-invalid value (`error_code`) | 1 | `MALFORMED`, index 2 |
| Reorder receipts 2 and 3 | 1 | `LINK_BROKEN`, index 2 |
| Delete a middle receipt (index 3) | 1 | `LINK_BROKEN`, index 3 |
| Drop the DENY receipts after the last checkpoint (keep 10 of 12) | 1 | `TRUNCATED`, detail `MISSING_DENY_RECEIPT` |
| Drop the anchored checkpoint 10 from the export | 1 | `TRUNCATED`, detail `ANCHOR_NOT_IN_EXPORT` |
| Corrupt one receipt signature | 1 | `BAD_SIGNATURE`, index 1 |

## What this shows and what it doesn't
- Every edit, removal or reorder up to the last checkpoint is detected. A dropped tail is caught by the decision-log
  cross-check, and a dropped checkpoint by the anchor dir.
- The ADR-018 limits still hold:
  - a key holder can re-sign, and that is ruled out only if the anchor files were committed before the attacker
    could change them;
  - receipts after the last checkpoint are covered only by links, unless the decision log shows a missing DENY.
- A local `sign-each` and checkpoint cadence were used, as noted under Setup. The campaign default (checkpoints
  every 50) gives the same guarantees, with fewer checkpoints.
