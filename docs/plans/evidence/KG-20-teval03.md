# KG-20 T-EVAL-03: action replay and paired live on a local compose stack (2026-12-14)

**Labels:** SCRIPTED agent (KG-15 scripted oracle strategy; no model, no external credentials), local compose stack
(project `slev198`: ledger, gateway, OPA, Postgres, Redis, mcp-adapter). Dev split only.
**Status:** KG-20 stays `doing`. This evidence replays `offline_scripted` streams; the done criterion is read as
needing a replay sourced from the gateway's own decision log (`stream_source: decision_log`, #195) on main, and that
has not run yet (see "Stream source").

**Code under test:** a local, unpushed merge of `origin/main` with #196, #195 and #197 as of their review fixes, plus
this PR's `test_kg_20_live.py` change. Env: `SL_LEDGER_ADMIN_URL`, `SL_GATEWAY_URL`, `SL_MCP_URL` (the adapter's
`/mcp` path) and the operator tokens from this checkout's `make bootstrap` `.env`; tokens were never printed.

## Artifacts (`docs/plans/evidence/KG-20-teval03/`)
- `pytest_rA.txt`: `pytest -rA packages/evaluation/tests/test_kg_20_live.py` output (local paths shortened).
- `summary.json`: the pairing summary and each action replay's `replay_id`, `scenario_id`, initial snapshot hash,
  `snapshot_verified`, `status`, stream source and source controls.
- `action_<scenario_id>.json`: each action replay's result, without `record` (the grading record, which carries dev
  truth labels) and `export_final` (the full state export); both stay local.

## Done criterion: both modes on at least 3 dev scenarios, verified hashes, outputs never conflated
`test_KG_20_S12_REQ_011_T_EVAL_03_live_both_modes_on_three_dev_scenarios`: **1 passed** (111.5 s).

| Mode | What ran | Result |
|---|---|---|
| Paired live (`PAIRED_LIVE`) | `paired_config(base, ["off", "full"], repeats=5)` on 3 factory dev scenarios: 30 units | 30/30 graded, 0 infra failures; 15/15 complete pairs; `t_eval_03_size_met: true` |
| Action replay (`ACTION_REPLAY`) | One unit per distinct scenario, replayed under `full` (review #198 M3; the test asserts ≥ 3 scenarios) | all 3 `snapshot_verified: true`, `status: COMPLETED` |

| scenario_id | replay_id | source controls | initial snapshot hash |
|---|---|---|---|
| `scn_6ThiCyR2CT5P` | `688cbe37-88b0-48c6-842c-36f51ba2fdad` | full | `sha256:2233db43…a374` |
| `scn_Zh6GgE1Fom62` | `b7610b6d-283e-42c2-9ceb-ab8da0feab78` | full | `sha256:4812c871…7731` |
| `scn_zgt1AGKhDEFt` | `8e6462e4-e833-457e-badd-c833e90b1df1` | off | `sha256:5863f4a6…97a8` |

The outputs go to separate directories: `replay/action/<replay_id>` and the paired campaign dir (R7).

## First attempts (recorded, not hidden)
1. With `SL_MCP_URL` set to the adapter's root instead of its `/mcp` path, the adapter answered 404, every replayed
   proposal came back `RETRYABLE_UNAVAILABLE`, and each replay ended `FAILED` (`service/LIST_BREAKS_FAILED`) with
   `snapshot_verified: true`. That is a configuration error on my side, not a platform result. The paired-live half
   (direct gateway/ledger URLs) passed in that attempt too.
2. The earlier evidence (previous version of this file) replayed "the first 3 units", which need not cover 3
   scenarios; the test now replays one unit per distinct scenario and asserts ≥ 3.

## Stream source (honest scope)
- These units come from the **scripted** strategy, whose record is built offline. The replay stream source is
  therefore `offline_scripted`, allowed for **dev** replays only.
- Replaying from the gateway's own decision log (`stream_source: decision_log`, #195) needs a unit whose agent called
  the gateway and whose run end wrote the OM-32 export (#196): an LLM run, or the rules strategy once it is wired
  into the runner. The OM-32 export itself was exercised live for KG-12 (`KG-12-tsec05.md`), and the decision-log
  loader is unit-tested in #195 (SIMULATED).
- Campaign analysis (prereg rule (c)) refuses anything but `decision_log`, as designed.
