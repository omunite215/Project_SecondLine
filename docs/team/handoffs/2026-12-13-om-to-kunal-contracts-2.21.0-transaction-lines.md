# Handoff: Om → Kunal · contracts 2.20.0 → 2.21.0 (OM-34) (2026-12-13)
OM-34 supervisor posted-lines read route · §8 §11 §12 · ADR-024 (PROPOSED) · REQ-008 · T-SEC-01 T-SEC-03 · PR #175 · answers your 2026-12-05 request · unblocks KG-11 I9

## What changed
- contracts **2.21.0** (minor): new `runs/transaction_lines.schema.json` and `openapi/ledger-supervisor.yaml` 1.0.0, plus the generated py model. The MCP catalog `contracts_version` was regenerated.
- Route: `GET /supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines`, served by the ledger.
- Realm (ADR-024): its own Spring chain (`/supervisor/**`), GET only, everything else denied.
  - Token: Ed25519 service JWT with `typ sl-svc+jwt`, `iss secondline-supervisor`, `sub supervisor` and **`aud ledger-supervisor`**; lifetime ≤ 5 min, 30 s skew.
  - The ledger reads the public key from env `LEDGER_SUPERVISOR_JWK_PATH`. Compose mounts `secrets/supervisor-service.pub.jwk` read-only.
  - Blank path: the realm trusts nobody. Bad key: the ledger doesn't start.
  - Gateway, run, operator and review tokens never verify here, and this token verifies nowhere else.
- Ledger V017 stamps `(run_id, action_id)` on every journal and securities header. Lines are grouped by the action's `(ns, run_id, action_id)`.

## How to use it now
- Response: `{ns, run_id, transaction_id, action_id, committed_at, lines[]}`.
- Each line has `ledger` (`cash` | `securities`), `entry_ref`, `entry_type`, `reverses_entry_ref` (nullable), `line_no`, `account_code` and `side` (`D` | `C`).
  - Cash lines add `currency` + `amount`; securities lines add `isin` + `quantity`.
  - A line never has both (`oneOf`, `unevaluatedProperties: false`). Amounts and quantities are decimal strings.
- Example: `packages/contracts/examples/runs/transaction_lines.json`.
- Errors, all from errors.json:
  - **403 PERMISSION_DENIED**: the token is missing, invalid or for the wrong audience; the run isn't in ns; the tx isn't named by exactly one EXECUTED receipt of that run; or there are no stamped lines (including pre-V017 history). Never 404.
  - **422 DOMAIN_INVALID**: malformed id.
  - **503**: ledger DB unavailable, so retry.

## Breaking?
No. It's additive: no existing schema, route or field changed. Invalid examples: `examples/invalid/runs/transaction_lines_{cash_line_with_isin,securities_line_with_amount}.json`.

## What I need back
- **KG-11** (your list on #175, confirmed):
  - pass `ns`;
  - I9 matches `account_code == "1900"` exactly, and sides are `D`/`C`;
  - 403 → `None` (stays a fail-closed I9 alarm);
  - retry 503;
  - the signer mints `ledger-supervisor` and `gateway-internal` from the same key.
- **S900:** I9 stays cash 1900 only, per ADR-016, unless we amend it.
- **ADR-024:** please sign on #175.
- Not verified yet: a live supervisor read on `make up PROFILES="core app"`. It lands with KG-11's signer.
- Evidence:
  - `make contracts-check` OK; codegen idempotent;
  - OM_34_* tests: verifier 9, realm 11, action-id 6, lines 9;
  - ledger suite 479, with 1 known OM-13 cold-start flake that passes on rerun;
  - clean-clone `make kit-check` exits 0.
