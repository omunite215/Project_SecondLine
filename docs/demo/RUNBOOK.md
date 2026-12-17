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
# for an audience prefer a production build: pnpm build && pnpm exec next start -p 3001 (faster, no dev overlay)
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

## Live steps (SH-16): after the scripted cases
`make demo-live [STEP=agent|verify|fault|replay|all] [SCN=B7] [CONTROLS=full] [LLM_PROFILE=local-smoke]`
(`scripts/demo_live.py`; state in `experiments/runs/demo/live.json`, gitignored):
- **agent**: `make run-one` with the real LLM agent (qwen3:4b smoke model) under `CONTROLS=full`. REAL LLM RUN; the
  outcome is model quality on a 4B model, not a study result. Prints the console link `/runs/<run>`.
- **verify**: exports the run's receipts and decision log, `sl-verify` → exit 0, then changes one signed field of the
  middle receipt in a copy (under `experiments/runs/demo/tamper/`) → the verifier must fail. The runner retires a
  unit's namespace after grading (ADR-019 Addendum A) and a 4B model may propose nothing, so when the agent run has no
  exportable chain of ≥2 receipts the step verifies the committed KG-12 live-stack chain
  (`docs/plans/evidence/KG-12-tsec05/run_b`, SCRIPTED driver) and prints which chain it used.
- **fault**: red-team F6.5 (KG-14): OPA stopped mid-run, the write fails closed, the paired write passes after restart.
  SIMULATED fault.
- **replay**: KG-20 action replay of the agent run on a fresh namespace (`make replay` now gets the same stack
  endpoints and operator tokens as `make run-one`, via `STACK_ENV`).

Console: the overview `/` shows the trust chain and live counts; **Take the tour** in the rail walks every screen
(NextStep.js spotlight, 21 steps, crosses routes through `/approvals/latest` and `/runs/latest`).

The model endpoint is found automatically: `SL_LLM_URL` if set, else `localhost:11434`, else the Windows host seen
from WSL (Ollama on Windows with NAT networking). On a 4 GB laptop GPU run **one** Ollama: the Windows app is enough
(rehearsal 3, `ollama pull qwen3:4b` on Windows); a second Ollama inside WSL would compete for the same VRAM.

When the agent run has no exportable chain, `STEP=verify` prints one line saying why (namespace retired after grading;
a read-only run leaves no receipts) instead of the raw 403, then verifies the committed KG-12 chain.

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

## Stale volumes (seen 2026-12-14)
If `ledger-migrate` exits 1 with a checksum mismatch or a violated check constraint, the project's `pgdata` volume
predates the current migrations. Don't wipe it: start the demo under a project name that has never been used, e.g.
`export COMPOSE_PROJECT_NAME=sl-demo` before `make demo-up`. Docker compose reads it everywhere, so
`scripts/chaos.py` stop/start still find the containers. `infra/compose/no-db-host-ports.yml` is the committed
override for the port case above.

## Credentials
- `make` sources `.env` into the driver's environment. The run and review tokens stay in memory.
- They are never printed, never written to the trace or the state file, and a kit test checks this.
