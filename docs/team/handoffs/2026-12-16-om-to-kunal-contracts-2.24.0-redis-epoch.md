# Handoff · Om → Kunal · contracts 2.24.0 · Redis restart identity (OM-36, KG-15 O3)

**What changed (additive).**
- `runs/redis_epoch.schema.json`: `{redis_run_id, observed_at}`. `redis_run_id` is 40 lowercase hex (Redis `INFO server` `run_id`).
- `openapi/gateway-tools.yaml` 1.1.0 adds `GET /v1/redis-epoch`:
  - **200:** a `redis_epoch` body.
  - **403 `PERMISSION_DENIED`:** no operator credential, or any other bearer, including a run token.
  - **503 `RETRYABLE_UNAVAILABLE`:** Redis is unreachable, or its `run_id` is malformed. No stale id is ever served.
- Auth is the same operator secret as `POST /v1/runs` (`Authorization: Bearer $GATEWAY_OPERATOR_TOKEN`). No new identity.
- Decision record: ADR-014 Addendum F (PROPOSED, om ☑ kunal ☐).

**What you do (KG-15).**
- `HttpStack.health()`: GET the route before and after each unit and fill `Health.redis_run_id`.
  - A 503, a 4xx or a body that fails the schema → `None`. That keeps `redis_restart_unknown`; never guess.
- E10 rule 2 needs no change: before ≠ after → `redis_restart`; either one `None` → `redis_restart_unknown`.
- Generated type: `sl_contracts._generated.runs.redis_epoch` (after `make codegen-py`).

**Evidence.**
- `OM_36_RedisEpochTest` ×3: parse, a real Redis `DEBUG RESTART` changes the id, Redis down is unavailable.
- `OM_36_RedisEpochRouteTest` ×3: operator-only matrix, Redis down → 503 with no stale id, GET only.
- `make test-gateway`: 165 tests, 0 failed.
- `make contracts-check` OK; `make test-mcp` 36 passed (catalog regenerated for 2.24.0).

**Sign-off.** Kunal ☐ (approve the PR and tick ADR-014 Addendum F).
