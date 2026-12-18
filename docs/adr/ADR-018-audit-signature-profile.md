# ADR-018: Audit threat model & receipt signature profile
Status: ACCEPTED (om ☑ kunal ☑, SH-09, PR #34 + the SH-09 acceptance PR, 2026-12-13; Kunal's ☑ is his approval of that PR). Built by OM-14 (receipts, signatures, checkpoints) and KG-12 part 2 (#135, independent verifier)
Date: 2026-10-30 · Resolves: U9 (§25) · Spec: §11 (SEC-09) §12 · ADR-012 · REQ-009 · T-SEC-05 · RSK-09 · Tasks affected: SH-08 part 2 (signature + checkpoint vectors), OM-14 (receipts), KG-12 (audit-verifier)

## Context
§12 requires tamper-evident receipts for every decision, action and denial (ADR-012). It warns that "a simple hash chain without trusted external checkpoint is NOT strong tamper-resistance to privileged rewriting", and it leaves the signature profile (algorithm, canonicalization, key rotation) to an ADR. SH-08 part 1 (#33) fixes `receipt_hash`: sha256 over the JCS of the receipt minus `x-receipt-hash.exclude`, chained from `GENESIS`. It also shows in the vectors that a chain alone can't detect a dropped tail. This ADR names the attackers, says what signatures and checkpoints add, and states plainly what the verifier still can't see.

## Attacker models (SEC-09)
| # | attacker | can do | chain only | + signed checkpoint, digest outside the DB |
|---|---|---|---|---|
| A1 | accidental corruption (bug, partial write, bad migration) | flips or drops bytes | **detected** (HASH_MISMATCH / LINK_BROKEN) | detected |
| A2 | non-privileged service or agent | nothing: only the ledger role writes `audit_receipts` (OM-01 DB roles), and the table is append-only | n/a, blocked by DB grants (T-SEC-01) | n/a |
| A3 | privileged rewrite **without** the signing key (DB superuser, compromised ledger DB credentials) | edits, deletes, reorders, recomputes every hash | edit/delete/reorder **undetectable** if the whole suffix is rehashed; truncation undetectable | **detected** up to the last checkpoint: the rewritten chain no longer reaches the checkpointed `last_receipt_hash`, and the attacker can't re-sign. A dropped tail after the last checkpoint stays undetectable. |
| A4 | privileged rewrite **with** the signing key (full ledger-host compromise) | everything A3 can, plus re-signing | undetectable | detected **only** for history before a checkpoint whose digest already sits outside their reach (git-committed). Anything after it is undetectable. |

The verifier must report the A3 and A4 residue as a limitation, never as "verified" (T-SEC-05 "limited inability to detect"). The SH-08 vectors already do this (`undetectable_without_checkpoint`).

## Options (signature profile)
1. **Ed25519 over the UTF-8 bytes of the `receipt_hash` string (`"sha256:<hex>"`)** (recommended). There's a single canonicalization (JCS, already vectored). Ed25519 is built into the JDK (`EdDSA`, Java 15+) and into Python `cryptography`, and it's deterministic, so signature vectors are reproducible. Its weakness: `signature_key_id` isn't bound by the hash. That's harmless, because swapping it to another published key makes verification fail.
2. **Ed25519 over the JCS bytes of the full receipt including `signature_key_id`.** This binds the key id, but it needs a second canonical view and a second set of vectors, and gains no security over 1.
3. **HMAC-SHA256 with a shared secret.** Simplest, but any verifier that holds the key can also forge. It isn't independent verification, so it fails SEC-09.

## Decision (proposed)
Superseded where Addendum A differs (chain scope, key format, env var).
- **What gets signed:**
  - **Checkpoints, always.** One every 50 receipts per chain, and one at run end.
  - Per-receipt `signature` stays optional, off by default (ADR-012 "as time allows").
  - A checkpoint is `{checkpoint_version, chain_scope, count, last_receipt_hash, issued_at, signature_key_id, signature}`. It gets a new contract schema in part 2.
- **Algorithm:** Option 1. Ed25519 (RFC 8032) over the UTF-8 bytes of the hash string: `receipt_hash` for receipts, and for checkpoints the sha256 of the checkpoint's JCS minus `signature`. The signature is base64url without padding, in its one canonical spelling: a verifier refuses padding, non-alphabet characters and non-zero trailing bits (BAD_SIGNATURE), since lenient decoders accept several spellings of one signature (SH-08 part 2 `receipt_signature_tamper` vectors).
- **Chain scope:** one chain per ledger namespace (ADR-015). `chain_scope` is the namespace id, which never reveals the split (ADR-015 ID rules).
- **Keys:**
  - `signature_key_id` = `sl-receipt-<env>-v<N>`.
  - The private key is a PEM file **outside the repo**; its path is in env var `SL_RECEIPT_SIGNING_KEY`, read only by the ledger. It never appears in logs or traces (OM-15).
  - Public keys live in the repo at `infra/keys/receipt-public-keys.json`, as `{key_id, public_key, not_before, not_after}`.
  - **Rotation:** issue `v<N+1>`, and keep old public keys for verification. **Expiry:** the verifier rejects a signature whose `issued_at` falls outside that key's window.
  - The only key in the repo is the SH-08 test-only keypair, under `packages/contracts/test-vectors/receipts/`. It's named `sl-receipt-test-v1` and carries a gitleaks allowlist entry for that exact path. The ledger refuses any key id containing `-test-` outside tests.
- **Anchor:** every checkpoint is written to a file outside the ledger DB (the run's artifact directory). Its sha256 goes into the run manifest, and that digest is git-committed with the campaign results. That puts A3, and A4 before that commit, out of the attacker's reach.

## Consequences (tests, tasks, risks)
- SH-08 part 2:
  - signature vectors for the 5-receipt chain, using the test key;
  - checkpoint vectors;
  - tamper cases for a forged signature, a wrong key id, an expired key, and a chain that doesn't reach its checkpoint.
- OM-14 implements signing and checkpoints. KG-12 verifies them offline, using only public keys plus the committed digest.
- New contract: `receipts/checkpoint.schema.json`, plus the public-key list format.
- **Risk RSK-09:** a single-host demo means the ledger holds both the DB and the key, so A4 is realistic. Mitigation and claim limit: the report says "tamper-evident up to the last externally anchored checkpoint", never "tamper-proof".

## Verification (how we'll know it holds)
- T-SEC-05 runs, using the SH-08 vectors plus OM-14 integration tests:
  - modify, remove or reorder a receipt before a checkpoint → detected;
  - after the last checkpoint → reported as a limitation.
- A forged or expired signature is rejected by both the Java and Python implementations on the same vectors.
- `gitleaks` stays green with only the test-key path allowlisted.

## Addendum A (2026-12-06, OM-14): as built. ACCEPTED with the ADR, om ☑ kunal ☑ (2026-12-13)
These are the proposed defaults where this ADR and the OM-14 card left room; Om and Kunal confirm them in the OM-14 PR.
- **Chain scope = the run, not the namespace.** OM-08 built per-run chains (`UNIQUE(run_id, previous_receipt_hash)`, FK
  to agent_runs), and the run is the experimental unit (KG-15 `RUN=<id>`). `chain_scope` in a checkpoint is the run_id.
- **Key format = Ed25519 JWK** (`KeyGen`, the project's key tooling), not PEM. The kid follows `sl-receipt-<env>-v<N>`.
  `make bootstrap` writes `secrets/receipt-signing.jwk` (`sl-receipt-local-v1`) and its `.pub.jwk`. The env var is
  `SL_RECEIPT_SIGNING_JWK_PATH` (compose's `*_JWK_PATH` convention; ADR-018's `SL_RECEIPT_SIGNING_KEY` is still read as a fallback). Unset or unusable means the ledger doesn't start (as OM-07).
- **Public keys** (review #100). The list format is contracted: `receipts/public_keys.schema.json`, i.e.
  `{key_list_version, keys: [{key_id, public_key (Ed25519 public JWK, no private member can validate), not_before,
  not_after|null}]}`. `make bootstrap` writes `secrets/receipt-public-keys.json` in that format from the generated
  `.pub.jwk` (`scripts/receipt_keys.py`; never rewritten, and a different key is refused rather than swapped). The
  SH-08 test key ships as `examples/receipts/public_keys.json` and `test-vectors/receipts/public_keys.json`. A shared,
  committed `infra/keys/receipt-public-keys.json` comes with the first campaign key (KG-15/KG-16), because keys made
  per laptop must not be committed as if shared.
- **Export** (review #100). `GET /admin/v1/ns/{ns}/runs/{run_id}/receipts?after_seq=&limit=` (operator realm, keyset on
  seq, limit 1..500, default 200; the first page starts at GENESIS; `next_after_seq` null = end as of that read) and
  `GET …/checkpoints` (count order). `make export-receipts NS= RUN= OUT=` writes the chain as JSONL plus
  `<OUT>.checkpoints.json`, the input KG-12 reads.
- **Denials: the one rule** (review #100, the executor and the decision log share `ReceiptWriter.NO_RECEIPT`). A DENY
  receipt is written iff (1) the call carried a schema-valid action, so its digest is known; (2) the run is registered
  in the namespace; (3) there is a policy decision id; (4) the code is not in NO_RECEIPT = {PERMISSION_DENIED,
  RETRYABLE_UNAVAILABLE} (an unauthenticated or unregistered caller, an infrastructure failure: not a decision).
  - A ledger refusal is written by the executor in its own transaction after the rollback, best effort: a lost write
    is an AUDIT log line.
  - A gateway denial (`stage` ≠ `ledger`) is written with its decision-log row, in that transaction, when the entry
    carries `action_digest`. A `stage=ledger` log row adds nothing: the executor already wrote it, or the code is in
    NO_RECEIPT.
  - KG-12 cross-check (**built, #197**, on the OM-32 export, contracts 2.22.0, #187; unit tests, SIMULATED; the
    T-SEC-05 report against a live chain is still PLANNED, so the KG-12 card stays `doing`): with `--decisions` (the
    run's `make export-decisions` JSONL), a decision-log DENY with `action_digest` and `error_code` ∉ NO_RECEIPT needs
    a DENY receipt for its `action_id`. None is `TRUNCATED` detail `MISSING_DENY_RECEIPT`; a different digest is
    `HASH_MISMATCH` `DENY_DIGEST_MISMATCH`; a DENY receipt with no logged DENY is `MALFORMED` `ORPHAN_DENY_RECEIPT`.
    A `stage=ledger` refusal with no receipt is a lost best-effort write: limitation `ledger_refusal_receipt_missing`
    plus a count, not a failure. Without `--decisions` the verdict says `denials: not_checked`.
- **Checkpoint vectors and verdicts** (SH-08 part 2, `signatures.json`): `ok`, `MALFORMED`, `UNKNOWN_KEY`,
  `BAD_SIGNATURE`, `HASH_MISMATCH`, `LINK_BROKEN`, `CHECKPOINT_MISMATCH`, `TRUNCATED`. Receipts after the last
  checkpoint are `ok` with the limitation "not anchored", never "verified".
- **Anchors.** `SL_RECEIPT_ANCHOR_DIR` (compose: `experiments/anchors/`), one file per checkpoint, written after commit.
- **Residual risks (OM-14 adversarial review, 2026-12-06). These are known limits; none is claimed as protected.**
  - *Run-end checkpoint is PLANNED.* Today only every 50th receipt is checkpointed automatically. The run-end checkpoint
    exists only when the runner (KG-15, not built) calls `:checkpoint`. A run with fewer than 50 receipts and no call is
    chain-only. Against A3 (DB superuser), that run's whole chain can be rehashed or its tail dropped undetectably.
  - *Gateway DENY receipts are gateway assertions.* The ledger can't recompute their digest (it never sees the body),
    and a receipt doesn't say which side denied: only `error_code` tells them apart. A compromised gateway key could
    add DENY receipts to its own namespace's runs, or suppress them by omitting `action_digest`. A2 ("non-privileged
    service: nothing") is therefore too strong for the gateway. A `source` field is a candidate for contracts 2.12.
    `issued_at` on every receipt and checkpoint is the ledger's clock, never the gateway's `at`.
  - *Not every denial gets a receipt.* PERMISSION_DENIED, RETRYABLE_UNAVAILABLE, raw DB errors (deadlock and
    serialization failures) and gateway `stage=ledger` denials (ledger unreachable, outcome unknown) have only their
    decision-log row. A ledger refusal's receipt is best effort, in its own transaction: losing one is an AUDIT log line,
    not yet a durable per-run flag. KG-12's decision-log cross-check (#197) is the backstop, and only where it is run:
    - a run verified without `--decisions` still has no missing-DENY detection (`denials: not_checked`);
    - the cross-check trusts the export it is given. A JSONL has no end marker, so a cut tail is invisible (limitation
      `decision_log_tail_unbound`), and gateway denials reach both the receipt and the log from the same gateway (A2), so a compromised gateway that
      drops both the receipt and its log row is still undetected;
    - without `--run-id` the export isn't bound to the run (`decision_log_run_not_bound`).
  - *Key windows: enforced by the Python verifier only.* The list carries `not_before`/`not_after` (review #100). The
    Python verifier (KG-12, #135) enforces the window against `issued_at` and refuses with detail `KEY_NOT_VALID_AT`
    under the SH-08 verdict set (no new verdict name); the Java reference verifier doesn't.
  - *Run binding: Python verifier only.* KG-12 binds an export to one run with `--run-id` (its claim says so when that's
    missing) and reads anchors as `<dir>/<run_id>/<count>.json`, reporting a dropped anchored checkpoint as `TRUNCATED`
    detail `ANCHOR_NOT_IN_EXPORT`. The Java reference verifier doesn't compare `chain_scope` with the run it is given;
    it finds anchors by path.
  - *Keys.* A published test key is refused by its public key, not only by a `-test-` kid. A JWK whose `x` doesn't match
    its `d` is refused. `ledger.receipts.allow-test-key` can still be bound from the environment: compose never sets it,
    and only tests do. `KeyGen` writes the private JWK `0644` inside a `0700` `secrets/` directory so that the container
    can read it. This is an accepted local-demo limitation; campaign keys need `0600` and a container uid that matches.
  - *Anchors.* Files are created, never overwritten (`CREATE_NEW`). A failed write is a log ERROR and is not retried.
    The directory is writable by the ledger container until the files are committed to git (A4). Recording the anchor
    sha256 in the run manifest is PLANNED (KG-15).
  - *As built (anchor check):* KG-12 compares each checkpoint byte for byte with its anchor file. The claim holds only if
    those anchor files were git-committed before verifying; the Decision's "sha256 in the run manifest" is not built.
