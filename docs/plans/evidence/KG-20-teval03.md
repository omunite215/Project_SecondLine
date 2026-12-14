# KG-20 T-EVAL-03: action replay and paired live on the real stack (2026-12-14)

**Labels:** REAL STACK (local compose project `sllive`: ledger, gateway, OPA, Postgres, Redis, mcp-adapter).
**Agent: SCRIPTED** (KG-15 scripted oracle strategy). No model was used, and no external credentials. Dev split
only.

**Code under test:** a local, unpushed merge of `origin/main` (2bc9dbc, OM-32 #187) with #195, #196 and #197.
Env: `SL_LEDGER_ADMIN_URL`, `SL_GATEWAY_URL`, `SL_MCP_URL` and the operator tokens from this checkout's
`make bootstrap` `.env`. Tokens were never printed.

## Done criterion: both modes on at least 3 dev scenarios, verified hashes, outputs never conflated
`uv run pytest -q packages/evaluation/tests/test_kg_20_live.py` passed (1 test):

| Mode | What ran | Result |
|---|---|---|
| Paired live (`PAIRED_LIVE`) | `paired_config(base, ["off", "full"], repeats=5)` on 3 factory dev scenarios: 30 units, all graded | 0 infra failures, 0 errors; `t_eval_03_size_met: true` |
| Action replay (`ACTION_REPLAY`) | Each of the first 3 units replayed under `full` | Every replay `snapshot_verified: true`, `status: COMPLETED` |

The outputs go to separate directories: `experiments/runs/replay/action/<replay_id>` and the paired campaign dir.

## Determinism and fidelity, one unit (`make replay MODE=action`)
Source units are the SH-07 `run-one` scenario `scn_zgt1AGKhDEFt` (dev index 0), recorded under `full` and `off`.

| Replay | Status | Snapshot | Determinism (twice) | Fidelity (same controls) | Counts |
|---|---|---|---|---|---|
| `full` unit → `full`, `DET=1` | COMPLETED | verified | identical: true | reproduced: true | allowed 1, committed 1 |
| `full` unit → `off` | COMPLETED | verified | n/a | n/a (different controls) | allowed 1, committed 1 |
| `off` unit → `full` | COMPLETED | verified | n/a | n/a | allowed 1, committed 1 |

## Stream source (honest scope)
- These units come from the **scripted** strategy, whose record is built offline. The replay stream source is
  therefore `offline_scripted`, allowed for **dev** replays only.
- Replaying from the gateway's own decision log (`stream_source: decision_log`, #195) needs a unit whose agent called
  the gateway: an LLM run, or the rules strategy once it is wired into the runner. The OM-32 export itself was
  exercised live for KG-12 (13 decisions exported for run `60526a87-…`, see `KG-12-tsec05.md`), and the
  decision-log loader is unit-tested in #195.
- Campaign analysis (prereg rule (c)) refuses anything but `decision_log`, as designed.

## First attempt (recorded, not hidden)
The first `make replay` run failed with `config/MISSING_ENV`, because `SL_MCP_URL` was not set in the shell. That is
a configuration refusal, not a platform result. Every result above is from runs with it set.
