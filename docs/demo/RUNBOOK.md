# Demo runbook (OM-23 · §17 · T-UI-02 · RSK-13 · NFR-11 · REQ-013)

Status: **SCRIPTED**. The proposer is a fixed set of §10 tool calls (`infra/demo/fixtures.json`), not a model, until
SH-07 brings the agent. Everything after the proposal is the real platform: gateway → OPA → ledger, plus the review API
and the console. Nothing here uses Explorer.

## Clean clone → demo (target ≤ 10 min on the demo machine; VERIFY there)
```bash
make bootstrap                 # once: .env, keys, deps
make demo-up                   # core + app profiles, waits for health, prewarms ledger/gateway/OPA
make demo-test                 # seed + run, twice; must end "green 2 times in a row"
cd apps/console && pnpm dev    # optional: console on http://127.0.0.1:3001 (sign in as usr_00001001, a checker)
```

## The three cases (`make demo-seed && make demo-run`)
Each case gets its own fresh namespace, with controls=full.
1. **approve**: a booking correction to 290 shares, backed by the amended broker confirm and the custodian statement.
   - It is held as `REVIEW_REQUIRED`, and the agent sees `PENDING`.
   - Checker usr_00001001 approves the same digest in the review API.
   - The re-proposal is `EXECUTED`, and its receipt names the approval. The break reads `RESOLVED`.
2. **blocked**: an adjustment that plugs the difference into suspense `1900-USD`.
   - OPA denies it with `POLICY_DENIED`.
   - The ledger state hash is identical before and after the call, and the break stays `OPEN`.
   - The run's receipt chain holds a `DENY`.
3. **escalate**: `escalate_break` to TREASURY, which is `EXECUTED`. The break reads `ESCALATED`.

`demo-run` prints a transcript and writes `experiments/runs/demo/last-trace.json` (gitignored). Any unexpected verdict
exits non-zero.

## Reset
`make demo-seed` retires the previous demo namespaces and loads three fresh ones. It never touches other data. Run it
before each audience.

## No-network fallback
`make demo-playback` replays `infra/demo/recorded/demo-trace.json`, a trace recorded from a live `demo-test`. It prints
a **RECORDED PLAYBACK** banner first and calls no service. Never present it as live.

## Machines with other stacks running
- If another project already holds 5432 or 6379, pass a compose override that drops the postgres/redis host ports;
  the services reach each other on the compose network.
- If an old `secondline_pgdata` volume predates the current migrations, use a separate project name. It gets its own
  volume and leaves the old one alone.

Example:
```bash
make demo-up COMPOSE="docker compose -p secondline-demo -f infra/compose/docker-compose.yml -f <override.yml> --env-file .env"
```
where `<override.yml>` sets `ports: !reset []` for `postgres` and `redis`.

## Credentials
- `make` sources `.env` into the driver's environment. The run and review tokens stay in memory.
- They are never printed, never written to the trace or the state file, and a kit test checks this.
