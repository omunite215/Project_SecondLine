# Gateway (`services/gateway`)

The gateway is the policy enforcement point between the agent's tool calls and the ledger. Agent proposals reach it through the MCP adapter. For each call it runs: run token → input schema → budget/halt guard → OPA policy → ledger → typed result. The gateway authorizes and routes but **never mutates financial state itself**. The ledger validates and commits, the grader scores later, and the supervisor can halt a run's future calls through the gateway's internal halt route (ADR-013, ADR-014).

**Owner:** Om. Spring Boot · Java 21. Stateless except for Redis.

## Status

Built, with tests in this folder:

- Ed25519 run tokens,
- the tool pipeline with fail-closed error mapping,
- tool routing parity-tested against the ledger's internal API,
- OPA decisions with recent-decision context (full control only),
- durable budgets and halts (OM-12),
- secrets masking in logs and an allowlisted span exporter (OM-15, OM-17).

The on-path latency bench is SIMULATED.

## Layout (`src/main/java/com/secondline/gateway/`)

| package | what it does |
|---|---|
| `token/` | Ed25519 run JWTs bound to one run + namespace; signing key from a JWK file (missing = no start) |
| `pipeline/` | `ToolPipeline`: stage order, control conditions, fail-closed mapping |
| `web/`, `runs/` | tool + run controllers (strict JSON bodies, contract errors only); `POST /v1/runs` with Idempotency-Key |
| `route/` | every tool in `tools/INDEX.json` → READ / ACTION / SIMULATED / UNROUTED |
| `client/` | `LedgerClient` (separate service key, one ns per JWT), `PolicyClient` (OPA, 200 ms), decision log |
| `guard/` | budgets (calls, wall time, cost units), halts, per-run policy lock; ledger `agent_runs` is authoritative, Redis mirrors |
| `schema/` | input validation that returns `DOMAIN_INVALID` without echoing input |
| `observe/` | `gateway.onpath` timer (the H2 latency source), decision counters, span allowlist, untrusted trace headers dropped |

## Run and test

Prerequisites: Docker. The gateway runs in the compose `app` profile alongside the ledger, OPA and Redis.

```bash
make test-gateway                         # unit + Testcontainers tests
make test-policy                          # OPA policy tests (decision bundle + system.authz)
make up PROFILES="core app"
./gradlew :services:gateway:bootRun
./gradlew :services:gateway:test --tests '*OM_05_OnPathBench'   # SIMULATED bench → build/reports/om05-onpath.json
```

The end-to-end gateway-against-real-ledger test lives in the ledger module (`OM_05_GatewayAgainstLedgerTest`, Testcontainers).

## Key interfaces

- Implements `packages/contracts/openapi/gateway-tools.yaml` (agent-facing tools, schemas in `packages/contracts/tools/`) and `gateway-internal.yaml` (supervisor halt).
- Consumes `ledger-internal.yaml`. Run shapes are in `packages/contracts/runs/`, errors in `errors.json`.
- The control condition (off | monitor | full) comes from the run record, **never from the request**.
- Denied means the decision is persisted, a DENY receipt is issued, and the ledger is not mutated. If Redis is down, a durable halt still blocks; otherwise the call returns `RETRYABLE_UNAVAILABLE`.
- Spans and logs never carry tokens, keys or free text. Hidden truth never reaches the gateway.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- [ADR-013 service boundaries](../../docs/adr/ADR-013-service-boundaries-mcp-adapter.md) · [ADR-014 control conditions](../../docs/adr/ADR-014-control-conditions.md) · [ADR-021 approvals](../../docs/adr/ADR-021-approvals-in-ledger.md)
- Spec §8 §10 §11: `docs/spec/INDEX.md`
