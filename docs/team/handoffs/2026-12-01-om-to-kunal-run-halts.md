# Handoff: Om → Kunal · contracts 2.6.0 for OM-12 (run budgets, durable halts, supervisor halt route)
Branch `om/OM-12-budgets-halts` (stacked on #83) · §11 §8 · ADR-014 Addendum B (PROPOSED, Kunal ☐) · REQ-008 · T-SEC-07 · SEC-13

## What changed
- `VERSION` **2.6.0** (after #83 2.4.0 and #85 2.5.0).
- New `runs/halt_request.schema.json`: `reason` ∈ INVARIANT_VIOLATION | BUDGET_EXCEEDED | OPERATOR; `invariant` (`I1`–`I19`) required with, and only with, INVARIANT_VIOLATION. No free text.
- New `runs/run_status.schema.json`: `status` ACTIVE|HALTED (monotonic), `created_at`, `halt_reason`/`halted_at` iff HALTED, `history_incomplete`.
- `runs/decision_log_page.schema.json` gains `history_incomplete` (the gateway treats absent as true).
- `openapi/ledger-internal.yaml` 1.3.0: `GET …/ns/{ns}/runs/{run_id}`, `POST …:halt`, `POST …:history-incomplete` (gateway realm only).
- New `openapi/gateway-internal.yaml`: `POST /internal/v1/ns/{ns}/runs/{run_id}:halt` for the supervisor.

## How to use it now (KG-11 supervisor)
- Your `sink.halts` becomes this call: `POST http://gateway:8080/internal/v1/ns/{ns}/runs/{run_id}:halt` with `{"reason":"INVARIANT_VIOLATION","invariant":"I10"}`. `ns` comes from the event you acted on; the ledger rejects a run that isn't in it (403).
- Auth: an Ed25519 JWT signed with `secrets/supervisor-service.jwk` (made by `make bootstrap`; mount the private half only into the supervisor). Header `alg=EdDSA`, `kid` = the key's kid, `typ=sl-svc+jwt`; claims `iss=secondline-supervisor`, `sub=supervisor`, `aud=gateway-internal`, `iat`/`exp` ≤ 5 min apart. Anything else → 403, before the body is read.
- Retry on 503 (`RETRYABLE_UNAVAILABLE`): the halt is idempotent and the ledger keeps the first reason.
- Semantics: halts stop **future** calls and actions in monitor/full (none in off); they never undo a commit. Budget halts (the gateway's own) apply in every condition.
- Python models for the new schemas are generated when this stack rebases onto main (`make codegen-py` is still `TODO(KG-01)` on this base).

## Breaking?
- No: additive schemas and routes. `decision_log_page.history_incomplete` is optional in the schema; the ledger always sends it.

## What I need back
1. Tick ADR-014 Addendum B (halt path through the gateway; budget halts durable in every condition).
2. Does KG-11 need anything in `halt_request` beyond reason + invariant id (e.g. the triggering event id)? It would be an opaque id, never free text.
