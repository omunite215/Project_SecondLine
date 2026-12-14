# Runbooks (OM-24)

§7 §12 §21 · REQ-015 · NFR-05. Local, synthetic stack only. Commands are run from the repo root. Credentials stay
in `.env` and `secrets/`. Never paste them into a terminal transcript, an issue or a chat with an assistant.

## 1. Setup (clean clone)
1. `make bootstrap`
   - Creates `.env` with random values for every `*PASSWORD/*SECRET/*TOKEN/*KEY` and leaves settings such as
     `LEDGER_KAFKA_BOOTSTRAP` empty.
   - Generates the Ed25519 JWKs in `secrets/`.
   - Never overwrites an existing value or key, and never prints one.
   - Re-run it after pulling: it appends only what is missing.
2. `make skills-check` (Claude Code users): the gate must be GREEN.
3. `make up PROFILES="core app"`: Postgres, Redis, OPA, the one-shot `ledger-migrate`, ledger and gateway; it waits
   for health (120 s cap).
   - Add `events` for Kafka, the outbox relay and the supervisor watch: `make up` then passes
     `LEDGER_KAFKA_BOOTSTRAP=kafka:29092` itself (export another value to override). Needed for monitor/full runs.
   - Add `obs` for traces and dashboards (`make obs-check`).
   - On a 16 GB laptop, never start every profile at once, and check `free -g` first.
4. Smoke checks: `make ps`, `make logs SVC=ledger TAIL=50`, `make obs-check` (with obs).

### Known setup failures
| Symptom | Cause | Fix |
|---|---|---|
| `make up` prints `secrets/<name> is missing` or `is a directory` | a key file is missing; Docker Desktop turns a missing bind source into an empty root-owned directory whatever the compose syntax, so `make up` checks first (`scripts/check_secrets.py`, OM-19) | `make bootstrap` |
| ledger exits: "cannot read the receipt signing key file" | the stack was started with plain `docker compose` before the key existed, and Docker created an empty **directory** at `secrets/<name>.jwk` | `make bootstrap`: it replaces an *empty* directory at a key path with the key, and refuses a non-empty one (move that aside first) |
| `required variable … is missing a value: run make bootstrap` | `.env` predates a newer variable | `make bootstrap` (appends the missing keys only) |
| `Ports are not available … 5432` (or 6379, 8080, 8081) | another project's container holds the host port | stop that container, or run with an override file that drops host ports (`ports: !reset []`); the services talk over the compose network and don't need host ports |
| `ledger-migrate` fails on a check constraint in an old migration | the Postgres volume holds rows from an older schema | reset (section 2), or run under another compose project name (`docker compose -p sl-load …`), which gets a fresh volume |

## 2. Reset
- **Keep data:** `make down`, then `make up PROFILES="…"`.
- **Fresh database (destroys local synthetic data):** `make down`, then `docker volume rm secondline_pgdata`, then
  `make up`. The roles in `infra/db/init` run only on an empty volume, so do this after editing them.
- **Side-by-side stack** (load tests, a second branch): pass `-p <name>` to `docker compose`. It gets its own volume
  and network (`<name>_default`). For k6, set `make test-load K6_NETWORK=<name>_default`.
- **One namespace:** retire it with `DELETE /admin/v1/ns/{ns}` (operator bearer; `openapi/ledger-admin.yaml`). Every route for it then answers 403.
  Retiring keeps its rows (ADR-019 Addendum A): the ledger never deletes financial history.

## 3. Outbox relay crash or broker outage
How it works:
- Every commit writes its outbox row in the same transaction.
- The relay publishes in commit order under an advisory leader lock, stamps a row only after the broker acks, and
  stops a batch at the first failure.
- After 5 failures on one seq it logs ERROR. It never skips a row.

1. Look:
   - the `ledger_outbox_backlog` and `ledger_outbox_oldest_unpublished_age_seconds` gauges (Grafana overview, or the
     collector's `:8889`);
   - `make logs SVC=ledger TAIL=200`, filtered with `rg -n "outbox"`.
2. Broker down: commits continue and the backlog grows. Bring Kafka back (`make up PROFILES="core app events"`). The
   same relay drains the backlog in order (`OM_18_BrokerOutageChaosTest`).
3. Ledger crashed between publish and stamp: restart it. The relay republishes the unstamped rows, which is
   at-least-once delivery, so consumers dedupe by `event_id` (`T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything`).
4. One seq keeps failing (ERROR after 5): find the cause in the log. It records the class name, not the payload.
   - Never update or delete outbox rows by hand; the immutability and grant model forbids it.
   - Fix the cause and restart the ledger.
5. Never "fix" a backlog by marking rows published without publishing them. That loses events the supervisor relies
   on.

## 4. Key rotation
| Key | Where | Rotation (as built) |
|---|---|---|
| Gateway run-token key | `secrets/gateway-signing.jwk` | Generate a new JWK (move the old file aside, then `make bootstrap`) and restart the gateway. Run tokens are short-lived: outstanding runs need a new token (create a new run). |
| Gateway → ledger service key | `secrets/gateway-service.jwk` (+ `.pub.jwk` mounted into the ledger) | The ledger trusts exactly one public key (kid). Regenerate both halves, then restart the ledger and gateway together. There is a short outage; zero-downtime dual-kid trust is PLANNED. |
| Supervisor service key | `secrets/supervisor-service.jwk` (+ `.pub.jwk` mounted into the gateway) | Same pattern; restart the supervisor and gateway. |
| Receipt signing key | `secrets/receipt-signing.jwk`, kid `sl-receipt-<env>-v<N>` | Issue `v<N+1>`: `java services/gateway/src/main/java/com/secondline/gateway/token/KeyGen.java secrets/receipt-signing.jwk sl-receipt-local-v<N+1>` after moving the old file aside. **Keep the old public JWK** so earlier checkpoints still verify (ADR-018). Key validity windows (`not_before`/`not_after`) are PLANNED (ADR-018 Addendum A). The ledger refuses published test keys. |
| Operator tokens, DB passwords, review login secret | `.env` | Change the value in `.env`, then `make down && make up`. DB role passwords are set only on an empty volume (`infra/db/init`). For an existing volume, change them with `ALTER ROLE` as the superuser, or reset. |

## 5. Chaos and load reruns
- `make test-chaos` reruns every test the §12 matrix cites (ledger and gateway, Testcontainers, no running stack
  needed) and rewrites `docs/chaos-results.md`. A failing or missing test makes its row fail. Results are SIMULATED.
- `make load-fixtures` rebuilds the k6 episode from the contracts examples (schema-checked).
- `make test-load VUS=50 DURATION=2m MODES="off monitor full"` runs on a running `core app` stack and rewrites
  `docs/load-results.md` (for a `-p <name>` stack add `K6_NETWORK=<name>_default`). Only the two operator tokens are passed into the k6 container. The numbers are SIMULATED
  laptop measurements, not SLAs.

## 6. Halts and incidents
- **Halt a run:** the supervisor or an operator posts to the gateway's `POST /internal/v1/ns/{ns}/runs/{run_id}:halt` (`openapi/gateway-internal.yaml`).
  The halt is durable in Postgres first. It stops future calls and actions in monitor and full; budget halts apply in
  every mode. It never undoes, reverses or hides an earlier commit.
- **Suspected secret in a log or trace:**
  - logs pass through the masking pattern in each service's `logback.xml`, and spans through the allowlist exporter;
  - rotate the secret (section 4), then search with `rg -n "eyJ|Bearer " <log>` and never paste matches anywhere.
- **Suspected hidden-truth leak:** stop runs, keep the evidence, and tell the factory and evaluation owner (Kunal).
  The leakage scan is KG-05 (PR #55); `make leakage-check` prints TODO until it merges.
