# Handoff: Om → Kunal · contracts 2.10.0 → 2.11.0: signed receipts and checkpoints (OM-14, SH-08 part 2) (2026-12-06)
OM-14 · §9 §12 · ADR-012 · **ADR-018 Addendum A (PROPOSED: please confirm)** · REQ-009 · T-SEC-05 · SEC-09

| change | who reads it | breaking? |
|---|---|---|
| `receipts/checkpoint.schema.json` (new): `{checkpoint_version, chain_scope = run_id, count, last_receipt_hash, issued_at, signature_key_id, signature}`. checkpoint_hash = sha256(JCS minus `signature`); Ed25519 over the UTF-8 bytes of that hash string | KG-12 verifier | New |
| `runs/decision_log_entry.action_digest` (optional) | gateway → ledger only | Additive |
| ledger-admin 1.5.0 `POST /admin/v1/ns/{ns}/runs/{run_id}:checkpoint` → checkpoint | KG-15 runner (call it at run end) | New route |
| `test-vectors/receipts/signatures.json` + `scripts/signature_vectors.py` (reference verifier) | KG-12 | New. TEST-ONLY key `sl-receipt-test-v1` |

**What KG-12 can do now.**
- Verify every receipt signature in `signatures.json` and every tamper verdict. The verdict set is closed:
  `ok`, `MALFORMED`, `UNKNOWN_KEY`, `BAD_SIGNATURE`, `HASH_MISMATCH`, `LINK_BROKEN`, `CHECKPOINT_MISMATCH`, `TRUNCATED`.
- Resolve keys only from the pinned public key, never from the id inside the checkpoint.
- A real chain arrives as the run's receipts in `seq` order plus its checkpoints (anchor files `experiments/anchors/<run_id>/<count>.json`).
- `OM_14_ReferenceVerifierTest` already runs the Python reference verifier over a real ledger chain:
  - intact → `ok`;
  - edited + rehashed → `LINK_BROKEN`;
  - whole suffix rewritten → `CHECKPOINT_MISMATCH`;
  - dropped tail → `TRUNCATED`;
  - receipts after the checkpoint → `ok` + "not anchored".

**Receipts now include DENY.**
- A run's chain can have several receipts per action_id: DENY, REVIEW_REQUIRED, then EXECUTED.
- `error_code` is set on DENY.
- `evidence_validation` is `EVIDENCE_STALE` / `INSUFFICIENT_EVIDENCE` only when I3 was the refusal, else `NOT_CHECKED`.
- Your "missing denial" cross-check: every decision-log DENY with an `action_digest` and a stage other than `ledger` has a DENY receipt with `policy_decision_id = decision_id`. Every ledger-stage refusal has one from the executor.

**Signing.**
- Every checkpoint is signed. They are written automatically every 50 receipts, and at run end only when the runner (KG-15) calls `:checkpoint`. Until it does, a short run has no checkpoint (chain-only; ADR-018 Addendum A, residual risks).
- Receipt and checkpoint `issued_at` come from the ledger's clock. Gateway DENY receipts are gateway assertions: the ledger can't recompute their digest. Some denials have no receipt (see the Addendum).
- Per-receipt `signature` is off unless `SL_RECEIPT_SIGN_EACH=true`.
- Locally the key is `secrets/receipt-signing.jwk` (`make bootstrap`); pin its `.pub.jwk`.

Evidence:
- `OM_14_*` in services/ledger: vectors (Java = Python byte for byte), DENY receipts, gateway-denial receipts, checkpoints, reference verifier, bootstrap key;
- `tests/kit/test_sh_08_signature_vectors.py`;
- `make contracts-check`.
