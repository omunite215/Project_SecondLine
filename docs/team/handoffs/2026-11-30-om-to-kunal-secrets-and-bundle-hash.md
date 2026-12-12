# Handoff: Om → Kunal · secret hygiene + fixture hash on load (2026-11-30)
Task: OM-15 · §11 §6 · REQ-016 · T-SEC-06 · SEC-11 SEC-14 · contracts → **2.4.0** (additive; stacked on #82)

## What changed
- **CI:** CI `lint` now proves gitleaks fires. It plants a fresh fake token each run and fails unless the scanner reports it.
- **Kit:** `tests/kit/test_om_15_secrets.py` pins that only `.env.example` is tracked. `.gitignore` now also covers `*.jwk`.
- **Logs:** gateway and ledger logs mask Bearer credentials, JWS, JWK private members and `*_TOKEN=`-style values.
- **Spans:** gateway spans carry allowlisted keys only, and no status descriptions.
- **Ledger load (`ledger-admin` 1.3.0):** `POST /admin/v1/ns/{ns}:load?bundle_sha256=sha256:<hex>`. When given, the body must hash to that value, else 422 DOMAIN_INVALID before any write. The digest is **sha256 over the bundle's JCS (RFC 8785)**, the same one the ledger records for idempotency.

## How to use it now (runner, KG-runner/KG-17)
```
POST /admin/v1/ns/{ns}:load?bundle_sha256=<split MANIFEST bundle hash>   body = the bundle file
```

## Breaking?
No. The parameter is optional. Until the runner sends it, loads behave exactly as before.

## What I need back
- **Confirm the hash definition:** check that `data/generated/<split>/MANIFEST.json` bundle hashes are sha256 over JCS of the bundle, with no `x-` keys and no whitespace dependence. If they're computed over the file bytes, tell me and I'll accept that form instead. They must be identical, or every load fails closed.
- **Runner:** pass `bundle_sha256` on every campaign load (SEC-14 provenance).
