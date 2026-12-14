# Second-Line 2.0: architecture as built (OM-24)

§7 §11 §12 §21 · REQ-015 · T-DOC-01. This page describes what the code in this repository does today, at the head of
the `om/OM-24-docs` branch (stacked on OM-07 → OM-19, PR #106). Parts that exist only in open PRs or on the board are labelled
as such. The design intent lives in `docs/spec/` and `docs/adr/`. Threat model: `docs/security-threat-model.md`.
Runbooks: `docs/runbooks.md`.

## One sentence
An LLM agent proposes actions on one fictional bank's reconciliation breaks. A gateway authenticates and authorizes
each tool call (identity, schema, budgets, OPA policy), and the ledger revalidates and is the only component that
mutates financial state. Every decision leaves a hash-chained, signed receipt. An independent grader, outside the
runtime, scores outcomes against hidden truth that the runtime never sees.

## Components and trust boundaries

```mermaid
flowchart LR
  subgraph untrusted["Untrusted: proposes only"]
    AG["agent (LangGraph, KG-08)"]
  end
  subgraph edge["edge network"]
    MCP["mcp-adapter (OM-06)<br/>no credentials, forwards only"]
  end
  subgraph authority["Authority: below the tool boundary"]
    GW["gateway (Spring)<br/>run token · schema · budgets/halts · OPA · decision log"]
    OPA["OPA (Rego v1)<br/>default deny, bundle hash"]
    RD[("Redis<br/>advisory budgets/halts")]
    LG["ledger (Spring)<br/>realms · pre-commit verifier · ONE tx commit"]
    PG[("Postgres 17<br/>ledger schema, immutable journals,<br/>receipts, outbox")]
  end
  subgraph async["Asynchronous"]
    K[["Kafka ledger.events"]]
    SUP["supervisor (KG-11)<br/>may halt FUTURE actions"]
  end
  subgraph humans["Humans"]
    CON["console (OM-21)"]
  end
  subgraph privileged["Privileged: never reachable from the runtime"]
    FAC["scenario factory (KG-03)<br/>writes truth"]
    GR["grader (KG-06)<br/>reads truth"]
    AV["audit verifier (KG-12)"]
  end
  AG -- "MCP tool call" --> MCP -- "run token" --> GW
  GW -- "policy query" --> OPA
  GW <--> RD
  GW -- "service JWT (one ns)" --> LG
  LG --> PG
  LG -- "outbox relay" --> K --> SUP -- "halt (service JWT)" --> GW
  CON -- "reviewer token" --> LG
  FAC -- "world bundle (no truth)" --> LG
  GR -. "exports + truth" .- FAC
  AV -. "receipts + checkpoints" .- LG
```

| Boundary | What crosses it | How it is enforced | Code / ADR |
|---|---|---|---|
| agent → gateway | tool calls with a short-lived run token (Ed25519, run_id and ns bound) | token verified on every call; body run_id must equal the token's; unknown tool or schema-invalid body = DOMAIN_INVALID, never routed | `services/gateway/.../token`, `pipeline/ToolPipeline` · ADR-013 |
| gateway → OPA | `input` = tool, action, run controls, recent decisions | default deny; OPA answers carry the bundle hash; no answer = RETRYABLE_UNAVAILABLE (full mode) | `infra/opa/` · OM-10 |
| gateway → ledger | service JWT signed by a separate key, scoped to one namespace | ledger checks issuer, audience, kid, 30 s skew, ≤ 5 min life, and that the ns claim matches the path | `services/ledger/.../security` · OM-07 |
| operator/harness → ledger admin | operator bearer (≥ 32 chars, constant-time compare) | its own realm; agent and service tokens refused there | OM-07 |
| reviewer → ledger review | reviewer token (ephemeral EdDSA, 1 h) | its own realm; only `checker` decides, as itself, and maker ≠ checker is also a DB trigger | `review/` · ADR-022 (PROPOSED) · OM-20 |
| supervisor → gateway | service JWT on the halt route | halts are durable in Postgres first; a halt never undoes a commit | OM-12 · ADR-014 |
| factory → ledger | world bundle | BundleGuard rejects truth keys, canaries and B-labels; `bundle_sha256` pins the split MANIFEST fixture | `load/BundleGuard` · OM-15 SEC-14 |
| runtime → grader | nothing at runtime; namespace exports afterwards | truth lives only in the factory and the grader; DB roles separate `eval` (only grader_ro reads) | ADR-015 · `infra/db/init` |

## Write path (one action)

1. The agent calls `propose_*` / `escalate_break` through the MCP adapter.
2. The gateway runs its stages in order: run token, schema, durable budget/halt check, then (full mode) the policy
   context fetch and OPA. Every decision is logged with the bundle hash, and a DENY becomes a DENY receipt with zero
   ledger mutation.
3. The ledger reverifies in one transaction:
   - run binding;
   - run active (`FOR SHARE`);
   - break locked;
   - in full mode, the evidence versions (I3), the type validator and the approval binding (digest + state version);
   - idempotency (one effect per key).
   It then writes the domain change, the receipt and the outbox row in that **same** commit.
4. Effects:
   - EXECUTED (200);
   - REVIEW_REQUIRED (202 hold; a checker decides by digest, and the approval is single-use with a 30 min expiry);
   - a typed refusal with a DENY receipt.
5. The outbox relay publishes committed events to Kafka in commit order, at least once. The supervisor consumes them
   and may halt future actions.

Money, quantities, prices and FX are BigDecimal / NUMERIC / decimal strings end to end. ArchUnit bans
`float`/`double` in the ledger. Journals balance per currency inside the DB transaction (deferred triggers), and
committed rows are immutable: corrections append reversals.

## Real vs stub vs planned (at this branch)

| Part | Status | Evidence |
|---|---|---|
| ledger: domain, journals, positions, loader, reads, admin | built, merged to `main` (OM-03/04) | `make test-ledger` |
| ledger: realms, verifier + one-tx write path, idempotency, approvals, outbox relay, signed receipts, review API | built, in PRs #61 → #102 (stacked; waiting on review) | per-card board evidence; `make test-ledger` |
| gateway: tokens, pipeline, OPA client, budgets/halts, observability | built, in PRs #61 → #101 | `make test-gateway` |
| OPA decision bundle + system.authz | built (OM-10, PR #82) | `make test-policy`; `tests/infra/test_om_10_policy_e2e.py` |
| outbox → Kafka | built (OM-13, PR #99); relay on only when `LEDGER_KAFKA_BOOTSTRAP` is set (`make up` sets it with the events profile, SH-16) | `OM_13_*`, `OM_18_BrokerOutageChaosTest` |
| chaos matrix | built (OM-18, PR #103); SIMULATED | `make test-chaos` → `docs/chaos-results.md` |
| load harness | built and measured on Om's laptop (OM-19, PR #106); SIMULATED, Kunal's laptop VERIFY | `make test-load` → `docs/load-results.md` |
| MCP adapter | built, in PR #80 (OM-06), not on this branch | PR #80 |
| agent (LangGraph) | in PR #90 (KG-08) | PR #90 |
| supervisor | in PR #58 (KG-11), changes requested | PR #58 |
| scenario factory, grader, audit verifier | in PRs #54/#55/#57, #89, #91 (Kunal) | those PRs |
| review console | PLANNED (OM-21/22); API side built (OM-20) | `OM_20_*` |
| runner, campaigns, stats, replay, eval API | PLANNED (KG-13…KG-22) | board |
| demo environment | PLANNED (OM-23) | board |

Stubs in tests:
- The gateway's unit tests use a stub ledger and stub OPA.
- The cross-service e2e (`OM_05_GatewayAgainstLedgerTest`) runs the real gateway against the real ledger and
  Postgres in Testcontainers.
- OPA end to end runs in compose (`tests/infra`).

## Data flows that must never happen
Hidden truth (Truth docs, `truth_ref`, `SLCANARY-` canaries, root-cause labels) never reaches the agent, MCP adapter,
gateway, ledger, supervisor, console, prompts or traces. The guards:
- schema split (`x-privileged`, contracts-check);
- BundleGuard on load;
- the ledger schema has no truth columns (`OM_03_noTruthColumns`);
- read and review responses carry symptoms only (`OM_04_noTruthInAnyResponse`, ADR-022);
- span and log allowlists (OM-15, OM-17).
The CI leakage scan (KG-05, PR #55) is the repository-wide gate.

## API contracts
Every cross-service shape lives in `packages/contracts/` (JSON Schema 2020-12, versioned; currently 2.12.0 at this
branch):
- `openapi/gateway-tools.yaml`: the 19 agent tools and `POST /v1/runs`;
- `openapi/gateway-internal.yaml`: supervisor → gateway (halts);
- `openapi/ledger-internal.yaml`: gateway → ledger;
- `openapi/ledger-admin.yaml`: harness → ledger;
- `openapi/review.yaml`: console → ledger;
- `openapi/eval.yaml`: eval API, PLANNED;
- `errors.json`: the typed error codes every service returns.
