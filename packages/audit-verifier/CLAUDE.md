# packages/audit-verifier — independent receipt-chain verifier (owner: Kunal)
Python, stdlib only, deliberately independent of the Java implementation, the factory and scripts/receipt_vectors.py (same spec, different code). Must pass packages/contracts/test-vectors/receipts.
```text
src/sl_audit/jcs.py       RFC 8785 JCS, integers only; rejects floats, unsafe ints, lone surrogates, duplicate keys, trailing tokens
src/sl_audit/chain.py     receipt_hash (sha256 over JCS minus x-receipt-hash.exclude) + GENESIS links; closed verdict set
src/sl_audit/__main__.py  `sl-verify <receipts.json|jsonl>` → one JSON verdict; exit 0 intact / 1 tampered or malformed / 2 usage
```
Commands: `make test-audit` · `make verify-chain FILE=<receipts.json|jsonl>`
- Verdicts: ok (always with `limitation: undetectable_without_checkpoint` and the ADR-018 claim), MALFORMED, HASH_MISMATCH, LINK_BROKEN (first bad index).
- Never print "verified": without a checkpoint a dropped tail or a fully rehashed privileged rewrite is undetectable (ADR-018 A3/A4).
- PLANNED: Ed25519 signatures + checkpoints (SH-08 part 2), missing-denial cross-check against the decision log (OM-14), anchors dir, `RUN=<id>` lookup (KG-15).
