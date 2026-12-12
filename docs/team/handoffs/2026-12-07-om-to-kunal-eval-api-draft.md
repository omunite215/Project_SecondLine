# Handoff om → kunal: eval API 1.1.0 draft (KG-21 shape, OM-22 consumer)
**What changed**: contracts VERSION 2.13.0 → 2.14.0. `openapi/eval.yaml` 1.0.0 → 1.1.0, additive only; the v1 `/v1/runs` and `/grade` routes are unchanged. The new schemas are in `packages/contracts/eval/`:
- `GET /v1/campaigns` (page, `?split=`) and `GET /v1/campaigns/{id}` → `eval/campaign.schema.json`: split, provenance, exploratory, arms (strategy × controls, model_id), config_ref + config_hash, prereg_ref, runs planned/graded.
- `GET /v1/campaigns/{id}/runs` (page, `?arm_id=`) → `eval/campaign_run.schema.json`; `outcome` appears only once a run is GRADED.
- `GET /v1/campaigns/{id}/metrics` → `eval/metrics_report.schema.json`, 409 STATE_CONFLICT until the campaign is ANALYZED:
  - metrics MET-01…12, each with estimate and ci_low/ci_high as decimal strings, an optional contrast arm, n_scenarios, n_runs and provenance;
  - `ci_method: cluster_bootstrap_by_scenario` (§14) and ci_level;
  - H1–H3 status with per-criterion `met`;
  - the MET-12 frontier (coverage MET-01 against risk MET-02 or MET-03).
- `POST /v1/replays` (Idempotency-Key) and `GET /v1/replays/{id}` → `eval/replay_request|replay_job.schema.json`:
  - `mode` is exactly ACTION_REPLAY or PAIRED_LIVE (ADR-007), one mode per job;
  - an ACTION_REPLAY job has replications = 1;
  - each job has legs with allowed/denied/committed and a final state hash, `snapshot_verified` (T-EVAL-03), and a diff of CASH, POSITION and BREAK_STATUS.
- `GET /v1/campaigns/{id}/export` → `eval/export_status.schema.json`: package_sha256, the files with their sha256, and chain_verification (VERIFIED, FAILED or NOT_RUN, plus checkpoint_anchored). `GET …/export.zip` returns the bytes.

**How to use it now**: the examples are in `packages/contracts/examples/eval/`, for instance `metrics_report.json`. All numbers in them are SIMULATED placeholders. `make contracts-check` and `tests/kit/test_om_22_eval_contract.py` pin the draft. OM-22 builds the console's lab, validation and export views against a schema-checked mock of this contract.

**Breaking?** No, the change is additive. Nothing implemented the new routes before this.

**What I need back** (KG-21; approve or change in the PR):
1. **H status vocabulary.** I added INCONCLUSIVE and NOT_ANALYZED alongside SUPPORTED and REJECTED. §27 only says "supported or rejected". Keep, rename or drop them?
2. **Frontier risk axis.** MET-02 or MET-03? §14 leaves it open, so the draft allows both.
3. **Held-out campaigns (golden rule 5).** The draft serves eval/blind campaign runs (`/runs`) and replays only once the campaign is ANALYZED; before that the API answers 409. `campaign_run` validates only with an `outcome` when GRADED and no outcome or `state_hash` before. Should a blind campaign even be listed before unblinding?
4. **Auth on the eval API.** The skeleton has none. The console calls it server-side. Do you want a bearer token (same realm as review?) before KG-21 ships?
5. **Archived-run replay.** This is U10. The draft replays only GRADED runs.
6. **Denominators and the pass^5 estimator.** These are U6. The schema only carries n_scenarios and n_runs.

## Changes from review #108 (2026-12-09)
- **Held-out gate (blocking).** `GET /v1/runs/{run_id}` and `GET /v1/runs/{run_id}/grade` now answer 409 STATE_CONFLICT for a run of an eval or blind campaign until that campaign is ANALYZED, the option you preferred. The runner (KG-15) records grades through the grader (KG-06) directly and doesn't read them back here. Dev runs are unchanged.
- **Export.** For an eval/blind campaign, `/export` reports NOT_READY and `/export.zip` answers 409 until ANALYZED.
- **CIs.** Each metric carries both `ci_low` and `ci_high` (`dependentRequired` both ways) or a `no_ci_reason`, never both. `eval_metric_ci_unlabelled` now has provenance, so it fails only for the CI (kit test pins it).
- **Replay jobs.** `snapshot_verified` and `diff` are required once COMPLETED and absent while QUEUED or RUNNING. FAILED may carry what was computed.
- **Exploratory.** One place only: a required campaign boolean `exploratory`. EXPLORATORY is gone from the provenance enum, because a REAL_LLM_RUN can be exploratory. The console still shows the EXPLORATORY label from the flag.
- **Blind titles.** A blind campaign's title must match `^Blind campaign [1-9][0-9]{0,5}$`. Eval and dev titles stay free text.
