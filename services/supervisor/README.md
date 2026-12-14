# Supervisor (`services/supervisor`)

The supervisor is the asynchronous detective layer. It consumes the ledger's committed events from Kafka (`ledger.events`, consumer group `sl-supervisor`), checks cross-action invariants, raises alerts, and can **halt a run's future actions** through the gateway. It never undoes, reverses or hides a commit (ADR-004). It sits after the commit, alongside the grader: the agent proposes, the gateway authorizes, the ledger commits, and the supervisor watches what was committed.

**Owner:** Kunal. Om reviews the rules. Python 3.12 · aiokafka 0.15.0 (pinned).

## Status

| item | status |
|---|---|
| I10 cross-action transitions · I11 freshness/as-of · I12 audit-sequence gaps | built; true-positive and false-alarm tests |
| I9 suspense growth | NOT_EVALUATED until the ledger's posted-lines route (OM-34) is wired in; runs in this mode are EXPLORATORY for I9 |
| Kafka consumer, replay-on-restart, dedupe, once-per-state-change alerts | built |
| Halt signing | fails closed (`HALT_UNAVAILABLE`, service stops) until an approved Ed25519 library is pinned; PLANNED |
| OTel spans + lag/delay metrics (KG-13) | built, off unless `SL_OTLP_ENABLED=true` |

Thresholds are tuned on the dev split only and frozen before the experiment campaigns.

## Layout (`src/sl_supervisor/`)

| path | what it does |
|---|---|
| `events.py`, `state.py` | event envelope → `Event`; per-run / per-break state |
| `invariants/` | I9–I12 detective checks |
| `kafka_adapter.py` | `ledger.events` → process; commit offset only after processing; missing `sl-ns` header / halt failure / error → incident, no commit, stop |
| `supervisor.py` | dedupe, alerts once per state change, halt sink, incidents, metrics; replay rebuilds state on restart |
| `halt_http.py` | `POST` to the gateway's internal halt route; never follows redirects; UUID-checked ids |
| `ledger.py` | read port for posted transaction lines |
| `obs/` | span per record continuing the Kafka `traceparent`; allowlisted keys only |

## Run and test

Prerequisites: the `events` profile (Kafka) on top of `core app`.

```bash
make test-supervisor                         # unit tests: invariants, alerts, halts, service loop
make up PROFILES="core app events"           # runs compose service sl-supervisor
uv run python -m sl_supervisor               # local run
```

The ledger's supervisor-health watch also needs `LEDGER_KAFKA_BOOTSTRAP=kafka:29092`; `make up` passes it whenever `PROFILES` has `events`. The service refuses to start unless `SL_SUPERVISOR_I9=not_evaluated` is set (compose sets it), so the I9 gap is always explicit.

## Key interfaces

- Consumes `packages/contracts/events/envelope.schema.json` events from `ledger.events`.
- Calls the gateway's halt route in `packages/contracts/openapi/gateway-internal.yaml` (`runs/halt_request.schema.json`).
- Reads posted lines through `packages/contracts/openapi/ledger-supervisor.yaml` (`runs/transaction_lines.schema.json`, ADR-024).
- **Fail closed:** if the supervisor is down or unhealthy, the ledger refuses monitor/full actions or marks the run `supervisor_gap`, and such runs are excluded.
- **Truth isolation:** the supervisor never sees hidden truth. It works only from committed ledger events.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- [ADR-014 control conditions (Addenda B, D)](../../docs/adr/ADR-014-control-conditions.md) · [ADR-024 supervisor read realm](../../docs/adr/ADR-024-supervisor-ledger-read-realm.md)
- Spec §8 (invariants I1–I12) and §12 (outbox): `docs/spec/INDEX.md`
