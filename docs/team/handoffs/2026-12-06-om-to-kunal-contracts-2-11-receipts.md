# Handoff: Om → Kunal · contracts 2.10.0 → 2.11.0: signed receipts and checkpoints (OM-14, SH-08 part 2) (2026-12-06)
OM-14 · §9 §12 · ADR-012 · **ADR-018 Addendum A (PROPOSED: please confirm)** · REQ-009 · T-SEC-05 · SEC-09

| change | who reads it | breaking? |
|---|---|---|
| `receipts/checkpoint.schema.json` (new): `{checkpoint_version, chain_scope = run_id, count, last_receipt_hash, issued_at, signature_key_id, signature}`. checkpoint_hash = sha256(JCS minus `signature`); Ed25519 over the UTF-8 bytes of that hash string | KG-12 verifier | New |
| `runs/decision_log_entry.action_digest` (optional) | gateway → ledger only | Additive |
| ledger-admin 1.5.0 `POST /admin/v1/ns/{ns}/runs/{run_id}:checkpoint` → checkpoint | KG-15 runner (call it at run end) | New route |
| `test-vectors/receipts/signatures.json` + `scripts/signature_vectors.py` (reference verifier) | KG-12 | New. TEST-ONLY key `sl-receipt-test-v1` |
| `receipts/public_keys.schema.json` (review #100): `{key_list_version "1.0", keys: [{key_id, public_key (Ed25519 public JWK; a private member can't validate), not_before, not_after\|null}]}`; `examples/` + `test-vectors/receipts/public_keys.json` carry the test key | KG-12 verifier (pin keys from this list) | New |
| ledger-admin 1.6.0 `GET …/runs/{run_id}/receipts?after_seq=&limit=` → `receipts/receipt_page.schema.json` `{run_id, items, next_after_seq}` and `GET …/runs/{run_id}/checkpoints` → `receipts/checkpoint_list.schema.json` (review #100) | KG-12, KG-15 | New routes |

**What KG-12 can do now.**
- Verify every receipt signature in `signatures.json` and every tamper verdict. The verdict set is closed:
  `ok`, `MALFORMED`, `UNKNOWN_KEY`, `BAD_SIGNATURE`, `HASH_MISMATCH`, `LINK_BROKEN`, `CHECKPOINT_MISMATCH`, `TRUNCATED`.
- Resolve keys only from the pinned public key, never from the id inside the checkpoint.
- A real chain arrives through the contracted export (review #100): `make export-receipts NS= RUN= OUT=x.jsonl` writes one raw DecisionReceipt per line, `seq` order from GENESIS (signatures, when on, top-level `signature` / `signature_key_id`), plus `x.jsonl.checkpoints.json` = `{run_id, items}`. Anchor files stay at `experiments/anchors/<run_id>/<count>.json`.
- Keys: `make bootstrap` writes `secrets/receipt-public-keys.json` in the public-key list format (never rewritten; a regenerated key is refused, not swapped).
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
- `NOT_CHECKED` means no I3 verdict on this receipt (off/monitor, or a DENY whose refusal wasn't an I3 finding); the schema description now says so (review #100).
- **The one denial-receipt rule** (review #100; the executor and the decision log share `ReceiptWriter.NO_RECEIPT`). A DENY receipt is written iff (1) the call carried a schema-valid action (digest known); (2) the run is registered in the ns; (3) there is a policy decision id; (4) the code is not in NO_RECEIPT = {PERMISSION_DENIED, RETRYABLE_UNAVAILABLE}.
- Your "missing denial" cross-check, exactly: a decision-log DENY with `action_digest`, `stage` ≠ `ledger` and `error_code` ∉ NO_RECEIPT has a DENY receipt with `policy_decision_id = decision_id`. A ledger-stage refusal with a code ∉ NO_RECEIPT has one from the executor, best effort (a lost write is an AUDIT line, not yet a durable flag).

**Signing.**
- Every checkpoint is signed. They are written automatically every 50 receipts, and at run end only when the runner (KG-15) calls `:checkpoint`. Until it does, a short run has no checkpoint (chain-only; ADR-018 Addendum A, residual risks).
- Receipt and checkpoint `issued_at` come from the ledger's clock. Gateway DENY receipts are gateway assertions: the ledger can't recompute their digest. Some denials have no receipt (see the Addendum).
- Per-receipt `signature` is off unless `SL_RECEIPT_SIGN_EACH=true`.
- Locally the key is `secrets/receipt-signing.jwk` (`make bootstrap`); pin its `.pub.jwk`.

Evidence:
- `OM_14_*` in services/ledger: vectors (Java = Python byte for byte), DENY receipts, gateway-denial receipts, checkpoints, reference verifier, bootstrap key;
- review #100: `OM_14_ReceiptExportTest` (pages = stored chain from GENESIS, bounds, 403/422, checkpoints), `OM_14_GatewayDenyReceiptsTest.OM_14_gatewayDenyWithANoReceiptCodeIsLoggedButNotChained`, `OM_14_ReceiptConcurrencyTest` (6 commits + 6 gateway DENYs on one run → seq 1..12, one valid chain; fails without the per-run lock), `tests/kit/test_om_14_receipt_scripts.py`; the reference verifier test now runs in CI (java job builds `.venv`) and fails, not skips, when `CI` is set and the venv is missing;
- `tests/kit/test_sh_08_signature_vectors.py`;
- `make contracts-check`.

## SH-08 part 2 completion (2026-12-09): per-receipt signature tamper vectors
`signatures.json` gains `receipt_signature_tamper`. Each of its 9 cases is `{name, signature_key_id, receipt_hash,
signature, expect}` and uses the existing closed verdict set, so no new verdicts:
- `good` → ok;
- `forged_signature`, `signature_of_another_receipt`, `hash_edited_after_signing` and `truncated_signature` →
  BAD_SIGNATURE;
- `unknown_key_id` → UNKNOWN_KEY;
- `padded_signature`, `non_alphabet_char` and `non_canonical_trailing_bits` → BAD_SIGNATURE.

**Please check this one in KG-12.** Python's `urlsafe_b64decode` (re-padded) accepts all three of those last spellings
as the good signature. A verifier must decode strictly and re-encode to compare; `scripts/signature_vectors.py`
`unb64u` is the reference. Java `ReceiptSigner.verify` now does the same.

The expired-key / key-window vector is still yours to decide: Addendum A says windows are contracted, not enforced,
and there is no verdict for them yet.
