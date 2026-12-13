# Audit verifier (`packages/audit-verifier`)

The audit verifier independently checks the ledger's hash-chained decision receipts. Every action the ledger executes, holds for review or denies produces a receipt. The receipts are chained from `GENESIS` and can be signed (Ed25519), with signed checkpoints every 50 receipts. This tool re-derives the chain, the signatures, the checkpoints and the anchor files from an export and returns one JSON verdict. It is written **independently** of the Java implementation, the scenario factory and `scripts/receipt_vectors.py`: same spec, different code, Python standard library only.

**Owner:** Kunal. Python 3.12, stdlib only.

## Status

Built (KG-12), with tests in this folder. It passes the shared vectors in `packages/contracts/test-vectors/receipts`. Still PLANNED:

- detecting a missing denial against the decision log (waits for a contracted decision-log export),
- `RUN=<id>` lookup through the runner's artifacts.

A removed receipted denial is already detected as `LINK_BROKEN` (in the middle of the chain) or `TRUNCATED` (at the tail, with a checkpoint).

## Layout (`src/sl_audit/`)

| file | what it does |
|---|---|
| `jcs.py` | RFC 8785 JCS, integers only; rejects floats, unsafe ints, lone surrogates, duplicate keys, trailing tokens |
| `chain.py` | `receipt_hash` (sha256 over JCS minus `x-receipt-hash.exclude`), GENESIS links, chain-only check |
| `ed25519.py` | RFC 8032 Ed25519 verification, strict |
| `signed.py` | pinned key list, receipt/checkpoint signatures, checkpoint hash, anchor bytes |
| `verify.py` | chain → signatures → checkpoints → run id → anchors; reports limitations |
| `__main__.py` | the `sl-verify` CLI |

## Run and test

```bash
make test-audit
make verify-chain FILE=<receipts.jsonl> KEYS=<public_keys.json> CHECKPOINTS=<file> RUN_ID=<uuid> ANCHOR_DIR=<dir>
make verify-chain FILE=<receipts.jsonl> CHAIN_ONLY=1
make export-receipts NS=<ns> RUN=<run_id> OUT=<file.jsonl>   # get a chain from a running ledger
```

Exit codes: `0` verified as stated · `1` tampered, untrusted or unverified · `2` usage error.

## Verdicts

Closed set: `ok`, `MALFORMED`, `UNKNOWN_KEY`, `BAD_SIGNATURE`, `HASH_MISMATCH`, `LINK_BROKEN`, `CHECKPOINT_MISMATCH`, `TRUNCATED`, `UNVERIFIED_SIGNATURES`. Tampering outranks signature results. Successful verification is reported as `chain_only` or `checkpointed`, never a plain "verified". The verdict also lists its limitations, for example `undetectable_without_checkpoint` or `checkpoint_not_anchored`.

## Key interfaces

- Reads `packages/contracts/receipts/decision_receipt.schema.json`, `receipts/checkpoint.schema.json` and `receipts/public_keys.schema.json`.
- Tested against `packages/contracts/test-vectors/receipts/`.
- Keys come only from the pinned key list, never from a receipt. The published TEST key is refused unless `--allow-test-key` is given (tests/demo). A verdict based on a test key states that it carries no real assurance.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- [ADR-018 audit threat model + signature profile](../../docs/adr/ADR-018-audit-signature-profile.md) · ADR-012 (receipts include denials) in the [decision register](../../docs/adr/README.md)
- Spec §12 (receipts, replay): `docs/spec/sections/12-outbox-audit-replay-concurrency-and.md`
