# packages/audit-verifier — independent receipt-chain verifier (owner: Kunal)
Python, stdlib only, deliberately independent of the Java implementation, the factory and scripts/receipt_vectors.py (same spec, different code). Must pass packages/contracts/test-vectors/receipts.
```text
src/sl_audit/jcs.py       RFC 8785 JCS, integers only; rejects floats, unsafe ints, lone surrogates, duplicate keys, trailing tokens
src/sl_audit/chain.py     FIELDS = the whole DecisionReceipt schema (pinned by test); receipt_hash (sha256 over JCS minus
                          x-receipt-hash.exclude) + GENESIS links; closed verdict set
src/sl_audit/__main__.py  `sl-verify [--chain-only] <receipts.json|jsonl>` → one JSON verdict; exit 0 intact / 1 tampered,
                          malformed or UNVERIFIED_SIGNATURES / 2 usage
```
Commands: `make test-audit` · `make verify-chain FILE=<receipts.json|jsonl>`
- Verdicts: ok (always `verified: chain_only` + `limitation: undetectable_without_checkpoint` + the ADR-018 claim), MALFORMED, HASH_MISMATCH, LINK_BROKEN, UNVERIFIED_SIGNATURES (first bad index; tampering outranks signatures).
- Any signature field → UNVERIFIED_SIGNATURES, exit 1, unless `--chain-only` (then ok with `signatures: not_checked`). Part 1 never checks Ed25519.
- Structure: unknown key, wrong type, bad uuid/sha256/timestamp, wrong const or enum → MALFORMED before hashing. When the schema changes, update FIELDS; `test_KG_12_fields_are_the_contract_ones` fails until you do. PENDING_CONTRACT = #96's delta; empty it when #96 lands.
- Never print plain "verified" (only `chain_only`): without a checkpoint a dropped tail or a fully rehashed privileged rewrite is undetectable (ADR-018 A3/A4).
- PLANNED: Ed25519 signatures + checkpoints (SH-08 part 2), missing-denial cross-check against the decision log (OM-14), anchors dir, `RUN=<id>` lookup (KG-15).
