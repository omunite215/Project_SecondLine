# services/gateway — policy enforcement point (owner: Om)
Spring Boot · Java 21. Stateless except Redis. Each tool call: token → schema → budget/halt → OPA → ledger → typed result. Never mutates financial state itself (ADR-013).

## Layout (OM-05; [Om] = Om writes it, learn card)
```text
com.secondline.gateway
  token/     RunTokens [Om] (Ed25519 run JWTs, G2/G3), SigningKeys (JWK file, missing → no start), KeyGen (+ <name>.pub.jwk)
  pipeline/  ToolPipeline.handle [Om] (stage order, conditions, fail-closed mapping); ToolCall/ToolResult/Stage
  web/       ToolController (strict JSON object bodies), RunController, ErrorAdvice (contract errors only),
             RedisEpochController: GET /v1/redis-epoch (OM-36, ADR-014 Addendum F) — operator only, checked before Redis is
             touched; guard/RedisEpoch reads INFO server run_id per request (exactly one 40-hex line), never cached; Redis
             down or malformed → 503 RETRYABLE_UNAVAILABLE. The KG-15 runner compares it before/after a unit (redis_restart)
  runs/      RunService: POST /v1/runs, operator token, Idempotency-Key, ledger registers the run first; OperatorCredential
             (the one constant-time operator check, shared with GET /v1/redis-epoch; set-but-short → no start) — OM-36
  route/     ToolRoutes: every INDEX.json tool → READ | ACTION | SIMULATED | UNROUTED (parity-tested vs ledger-internal.yaml)
  client/    LedgerClient (service JWT scoped to one ns, signed by the SEPARATE service key GATEWAY_SERVICE_JWK_PATH — OM-07;
             4xx pass-through only for contract errors; postAction sends X-Policy-Decision-Id = the call's pre-generated
             decision-log id and, in full, X-Policy-Bundle-Hash — OM-08 D6; OPA REVIEW_REQUIRED → routed with
             X-Policy-Decision: REVIEW_REQUIRED, the ledger holds it (202) — OM-11 ADR-021), PolicyClient (OPA, 200 ms), DecisionLog
             (OM-32: a schema-valid write action's entry carries proposed_action = the received body without agent_explanation,
             denied ones included; the ledger binds it to the entry and serves it in the operator decision export; a lost write entry
             sets the ledger's history_incomplete in every condition, the in-memory fail-closed set stays full-only)
  guard/     RunGuard → DurableRunGuard (OM-12): budgets (calls, wall, cost units, C_msg), halts, per-run policy lock.
             RedisRunStore mirrors; LedgerDurableRuns (agent_runs) is authoritative. Redis down → durable halt still
             blocks, else RETRYABLE_UNAVAILABLE. Tests: MemoryRunStore/FakeDurableRuns/Guards, TestRedis (one container)
  schema/    InputSchemas: DOMAIN_INVALID that never echoes input
  observe/   OnPathFilter: `gateway.onpath` timer (SLO buckets 1–500 ms; tool ∈ §10 or "unknown"; status; controls from the
             verified run or "none" — OM-17) · FilteringSpanExporter (keys, names, Resource = service.name) ·
             UntrustedTraceContextFilter (agent trace headers dropped: every call is a new root) · OM-17 `gateway.decisions`
             counter {tool, decision, error_code, controls, stage} in ToolPipeline; LedgerClient forwards only `traceparent`
             · SH-06 (c)+(h): `gateway.ledger.call` {tool, kind, status} in LedgerClient; OnPathContext (per-request
             ledger/decision-log nanos, verified run) → one raw sample per verified call → OnPathSampleWriter (bounded
             queue, off-thread; 5xx/IO retried with backoff (`_retried`), idempotent by request_id; `gateway.onpath_sample_dropped` / `_missed`, never changes a response)
  config/    GatewayConfig wiring; gateway.* properties in application.yml
```
## Commands
`make test-gateway` · `make test-sec` · `./gradlew :services:gateway:bootRun` · on-path bench (SIMULATED): `./gradlew :services:gateway:test --tests '*OM_05_OnPathBench'` → build/reports/om05-onpath.json
Gateway ↔ real ledger: `services/ledger/.../e2e/OM_05_GatewayAgainstLedgerTest` (Testcontainers). Test JVMs set `sun.net.httpserver.nodelay=true` (JDK stub servers stall ~40 ms/hop without it).
## Conventions
- The control condition (off | monitor | full) comes from the run record, never from the request (ADR-014).
- Spans carry run_id (path) and action_id (only if UUID-shaped); never tokens, keys or free text.
- `gateway.onpath` = request received → response sent. It is the H2 latency source: don't move its boundaries without SH-06 sign-off.
- Denied ⇒ decision persisted + DENY receipt; zero ledger mutation.
- Halts (ADR-014 Addendum B) stop future calls and actions; they never undo, reverse or hide an earlier commit.
- OPA context (OM-10, full only): `input.context` = recent ACTION decisions (ledger GET …/decisions?run_id=&break_id=) + `break_trade_count` for an ADJUSTMENT. Fetch failure → RETRYABLE_UNAVAILABLE before OPA. Policy-evaluated writes are serialized per run (context → OPA → ledger → log) by a Redis lock across instances; a lost action-decision log entry sets the ledger's `history_incomplete`, and the context fails closed on it (absent = incomplete) — OM-12.
- Secrets (OM-15): logs go through `src/main/resources/logback.xml` (`%replace` masks Bearer, JWS, JWK private members, *_TOKEN/_PASSWORD/_SECRET/_KEY=). Spans leave only via `observe/FilteringSpanExporter`: allowlisted keys (`ALLOWED`) on span, event and link attributes, and a status without its description. To add a span tag, add its key to `ALLOWED` with a reason.
- Read first: §8 §10 §11 shards; ADR-013/014.
