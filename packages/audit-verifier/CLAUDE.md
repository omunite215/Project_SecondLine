# packages/audit-verifier — independent receipt-chain verifier (owner: Kunal)
Python, stdlib only, deliberately independent of the Java implementation, the factory and scripts/receipt_vectors.py (same spec, different code). Must pass packages/contracts/test-vectors/receipts.
```text
src/sl_audit/jcs.py       RFC 8785 JCS, integers only; rejects floats, unsafe ints, lone surrogates, duplicate keys, trailing tokens
src/sl_audit/chain.py     FIELDS = the whole DecisionReceipt schema (pinned by test); receipt_hash (sha256 over JCS minus
                          x-receipt-hash.exclude) + GENESIS links; verify_chain = part 1 (chain only)
src/sl_audit/ed25519.py   RFC 8032 Ed25519 verify, stdlib, strict (S < L, canonical points, cofactorless)
src/sl_audit/signed.py    KeyList (receipts/public_keys.schema.json), strict base64url, receipt/checkpoint signatures,
                          checkpoint structure + hash (minus x-checkpoint-hash.exclude), file digest for the anchor
src/sl_audit/verify.py    verify(): chain → receipt signatures → checkpoints → anchor; limitations
src/sl_audit/__main__.py  `sl-verify <receipts> [--keys K] [--checkpoints C [--anchor sha256:..]] [--chain-only] [--allow-test-key]`
                          → one JSON verdict; exit 0 verified-as-stated / 1 tampered, untrusted, unverified / 2 usage
```
Commands: `make test-audit` · `make verify-chain FILE=<receipts> [KEYS=..] [CHECKPOINTS=..] [ANCHOR=sha256:..] [CHAIN_ONLY=1]`
- Verdicts are the SH-08 closed set: ok, MALFORMED, UNKNOWN_KEY, BAD_SIGNATURE, HASH_MISMATCH, LINK_BROKEN, CHECKPOINT_MISMATCH, TRUNCATED, plus UNVERIFIED_SIGNATURES. Tampering outranks signatures. UNKNOWN_KEY carries `detail`: NOT_IN_KEY_LIST, KEY_NOT_VALID_AT, TEST_KEY_REFUSED; an anchor mismatch is CHECKPOINT_MISMATCH with `detail: ANCHOR_MISMATCH`.
- Keys come only from the pinned list, never from a receipt. Key ids containing `-test-` are refused unless `--allow-test-key` (tests/demo), and then the claim says the verdict carries no real assurance.
- `verified` is `chain_only` or `checkpointed`, never plain "verified". Limitations: `undetectable_without_checkpoint` (chain only), `undetectable_after_last_checkpoint`, `checkpoint_not_anchored` (ADR-018 A4).
- The anchor is the sha256 of the checkpoint file's bytes, as the run manifest records it and the campaign commit pins it (`checkpoint_file_sha256` in the ok output).
- Signature without its key id (or the reverse) → MALFORMED. Signed receipts without `--keys` → UNVERIFIED_SIGNATURES unless `--chain-only`.
- Not detectable offline: denials the ledger never receipts by design (PERMISSION_DENIED, RETRYABLE_UNAVAILABLE). A removed receipted denial is LINK_BROKEN (middle) or TRUNCATED (tail, with a checkpoint).
- tests/vectors/{signatures,public_keys}.json are copies of #100's SH-08 part 2 vectors; the pin test compares them byte for byte once #100 lands (then delete the copies and read the contract ones).
- When the schemas change, update FIELDS / CHECKPOINT_FIELDS / KEY_FIELDS; the pin tests fail until you do. PENDING_CONTRACT = #96's delta; empty it when #96 lands.
- PLANNED: `RUN=<id>` lookup through KG-15's run artifacts.
