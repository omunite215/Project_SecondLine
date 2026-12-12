# packages/audit-verifier — independent receipt-chain verifier (owner: Kunal)
Python, stdlib only, deliberately independent of the Java implementation, the factory and scripts/receipt_vectors.py (same spec, different code). Must pass packages/contracts/test-vectors/receipts.
```text
src/sl_audit/jcs.py       RFC 8785 JCS, integers only; rejects floats, unsafe ints, lone surrogates, duplicate keys, trailing tokens
src/sl_audit/chain.py     FIELDS = the whole DecisionReceipt schema (pinned by test); receipt_hash (sha256 over JCS minus
                          x-receipt-hash.exclude) + GENESIS links; verify_chain = part 1 (chain only)
src/sl_audit/ed25519.py   RFC 8032 Ed25519 verify, stdlib, strict (S < L, canonical points, cofactorless)
src/sl_audit/signed.py    KeyList (receipts/public_keys.schema.json), strict base64url, receipt/checkpoint signatures,
                          checkpoint structure + hash (minus x-checkpoint-hash.exclude), anchor_bytes = JCS + "\n"
src/sl_audit/verify.py    verify(): chain → all-or-none signatures → receipt signatures → checkpoints → run_id → anchors; limitations
src/sl_audit/__main__.py  `sl-verify <receipts> [--keys K] [--checkpoints C [--run-id UUID] [--anchor-dir D]] [--chain-only] [--allow-test-key]`
                          → one JSON verdict; exit 0 verified-as-stated / 1 tampered, untrusted, unverified / 2 usage
```
Commands: `make test-audit` · `make verify-chain FILE=<receipts> [KEYS=..] [CHECKPOINTS=..] [RUN_ID=..] [ANCHOR_DIR=..] [CHAIN_ONLY=1]`
- Verdicts are the SH-08 closed set: ok, MALFORMED, UNKNOWN_KEY, BAD_SIGNATURE, HASH_MISMATCH, LINK_BROKEN, CHECKPOINT_MISMATCH, TRUNCATED, plus UNVERIFIED_SIGNATURES. Tampering outranks signatures. UNKNOWN_KEY carries `detail`: NOT_IN_KEY_LIST, KEY_NOT_VALID_AT, TEST_KEY_REFUSED; an anchor file that differs is CHECKPOINT_MISMATCH `detail: ANCHOR_MISMATCH`, a missing one `ANCHOR_MISSING`; a partly signed chain is MALFORMED `UNSIGNED_IN_SIGNED_CHAIN`; a wrong run is MALFORMED `RUN_ID_MISMATCH`.
- Keys come only from the pinned list, never from a receipt. The published TEST key is refused by key id (`-test-`) and by public key (`x`, as ReceiptSigner.PUBLISHED_TEST_KEYS) unless `--allow-test-key` (tests/demo); the claim says the verdict carries no real assurance only when a test key actually verified something.
- `verified` is `chain_only` or `checkpointed`, never plain "verified". Limitations: `undetectable_without_checkpoint` (chain only), `undetectable_after_last_checkpoint`, `checkpoint_not_anchored` (ADR-018 A4), `run_id_not_checked` (no `--run-id`), `no_checkpoint_exported` (empty `items`: a run under 50 receipts; verdict stays chain_only).
- Anchors (ADR-018 Addendum A): `--anchor-dir` is SL_RECEIPT_ANCHOR_DIR; every verified checkpoint must equal `<dir>/<run_id>/<count>.json` (JCS + "\n", written by CheckpointWriter after commit) byte for byte, and the anchor dir is the source of truth for which checkpoints exist: an anchored count the export left out (or above the chain length) is TRUNCATED `detail: ANCHOR_NOT_IN_EXPORT`, also for an empty export. That beats a re-signed DB only if the anchor files were git-committed first; the claim says so.
- Signature without its key id (or the reverse) → MALFORMED. Signed receipts without `--keys` → UNVERIFIED_SIGNATURES unless `--chain-only`.
- PLANNED (card NOT MET): missing-denial detection against the decision log (a decision-log DENY with action_digest and a code outside NO_RECEIPT needs a DENY receipt); waits for a contracted decision-log export. A removed receipted denial is already LINK_BROKEN (middle) or TRUNCATED (tail, with a checkpoint).
- tests/vectors/{signatures,public_keys}.json are copies of #100's SH-08 part 2 vectors; the pin test compares them byte for byte once #100 lands (then delete the copies and read the contract ones).
- When the schemas change, update FIELDS / CHECKPOINT_FIELDS / KEY_FIELDS; the pin tests fail until you do. PENDING_CONTRACT = #96's delta; empty it when #96 lands.
- PLANNED: `RUN=<id>` lookup through KG-15's run artifacts.
