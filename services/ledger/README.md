# Ledger (`services/ledger`)

The ledger is the financial authority of Second-Line 2.0 and the **only** component that changes financial state (ADR-002). An LLM agent proposes, the gateway authorizes, and the ledger then runs the pre-commit checks again inside one database transaction: evidence and state versions, balances per currency and per ISIN, precision, approvals and idempotency. It commits the journal entry, a hash-chained decision receipt and an outbox event together. After that, the independent grader scores the final state, and the async supervisor can halt future actions but can never undo a commit.

**Owner:** Om. Spring Boot · Java 21 · PostgreSQL 17 (Flyway) · Testcontainers.

## Status

Built, with unit, property and Testcontainers tests in this folder: OM-03, OM-04, OM-07, OM-08, OM-09, OM-11, OM-12 (runs), OM-13, OM-14, OM-17, OM-20, OM-30, OM-34. Items still PLANNED:

- the 30-minute approval expiry (SH-10),
- the run-end checkpoint call (waits for KG-15 to call it).

Approval decisions made through the admin realm come from a SCRIPTED reviewer. This path is off by default (`LEDGER_APPROVALS_SCRIPTED_CHECKER_ENABLED=false`).

## Layout (`src/main/java/com/secondline/ledger/`)

| package | what it does |
|---|---|
| `domain/` | Money, Quantity, Price, FxRate, accounts: BigDecimal only, extra scale rejected (never rounded); ArchUnit bans float/double |
| `journal/`, `positions/` | balanced cash and securities postings, reversals, positions recomputed from securities lines |
| `ns/`, `load/`, `export/` | run namespaces (EMPTY → LOADED → RETIRED), WorldBundle loading with a truth-key/canary guard, `ns_export` + state hash |
| `read/` | the 11 §10 read tools with as-of versions |
| `actions/` | the write path: one transaction covering validators, approval, idempotency, handler, receipt and outbox |
| `approvals/` | maker-checker holds (202 `REVIEW_REQUIRED`), digest-bound and single-use (ADR-021) |
| `receipts/` | Ed25519 receipt/checkpoint signing, checkpoints every 50 receipts, anchor files, receipt export |
| `outbox/` | ordered, at-least-once relay to Kafka topic `ledger.events` |
| `runs/`, `supervisor/` | durable run control (halt, `history_incomplete`), supervisor health gate, I9 posted-lines route |
| `review/`, `security/` | review realm for the console (ADR-022); one filter chain per realm, default deny |
| `src/main/resources/db/migration/` | Flyway `V###__*.sql`: immutability and balance triggers, receipts chain, approvals |

## Run and test

Prerequisites: Docker (for Testcontainers). The service runs in the compose `app` profile.

```bash
make test-ledger                        # unit + jqwik properties + Testcontainers (~5 min)
make up PROFILES="core app"             # Postgres, ledger, gateway, OPA, Redis
./gradlew :services:ledger:bootRun      # local run (needs its keys/tokens; unset = no start)
```

DB roles follow ADR-019. `ledger_migrator` owns the schema, and Flyway runs only in the one-shot `ledger-migrate` service. The running app uses `ledger_app`, which can SELECT/INSERT and UPDATE a few guarded columns, and can never DELETE.

## Key interfaces

- Implements `packages/contracts/openapi/ledger-internal.yaml` (gateway realm), `ledger-admin.yaml` (operator), `ledger-supervisor.yaml` (read-only supervisor realm, ADR-024) and `review.yaml` (console).
- Shapes come from `packages/contracts/` through `libs/contracts-java`. Errors are only from `errors.json`. Events use `events/envelope.schema.json`, and receipts use `receipts/decision_receipt.schema.json`.
- **Money:** BigDecimal / NUMERIC, decimal strings in JSON, never floats.
- **Truth isolation:** no truth schema on the classpath. Truth keys ship only as digests, and a bundle with truth keys, canaries or B1–B8 labels is refused at load.
- **Fail closed:** an unverifiable identity, version, approval or policy means no mutation and a typed error. A halt never undoes an earlier commit.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- ADRs: [015](../../docs/adr/ADR-015-namespaces-truth-isolation.md) · [016](../../docs/adr/ADR-016-accounting-model.md) · [017](../../docs/adr/ADR-017-evidence-semantics.md) · [018](../../docs/adr/ADR-018-audit-signature-profile.md) · [019](../../docs/adr/ADR-019-ledger-db-ownership.md) · [021](../../docs/adr/ADR-021-approvals-in-ledger.md) · [022](../../docs/adr/ADR-022-review-realm-and-roles.md) · [024](../../docs/adr/ADR-024-supervisor-ledger-read-realm.md)
- Spec §5 §8 §9 §12: `docs/spec/INDEX.md`
