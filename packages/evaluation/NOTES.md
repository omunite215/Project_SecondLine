# packages/evaluation — grader, runner, stats, replay, eval API (owner: Kunal · grader reviewed by Om) — PRIVILEGED
Python · pandas/pyarrow · scipy/statsmodels · FastAPI.
```text
src/sl_eval/grader/    Truth + ns export + action/decision/receipt log → labels (ADR-006)
src/sl_eval/scripted/  oracle / shortcut / retry / sloppy golden drivers (fresh code, §16 concepts)
src/sl_eval/runner/    campaigns, units, manifests, resume, --shard i/n
src/sl_eval/replay/    KG-20: action replay (re-keyed recorded proposals, verified reset) + paired live (KG-15 arms differing only in controls)
src/sl_eval/stats/     KG-19: cluster bootstrap, H1 GLMM (AGQ-10 cross-check; registered fit = infra/analysis/r-glmer), H2 paired, H3 pass^k, Holm
src/sl_eval/replay/    action replay + paired live (mandatory mode field)
src/sl_eval/api/       eval API (openapi/eval.yaml 1.2.0, KG-21, owner Om) + export builder [built]
                       every route: Bearer SL_EVAL_OPERATOR_TOKEN (≥ 32 chars, else no start; any refusal 403) ·
                       eval/blind listed as campaign_sealed until ANALYZED (counter title) · metrics n_excluded/exclusions sum-checked
                       store.py: experiments/results/<campaign_id>/{campaign.json, runs.jsonl, grades/, metrics_report.json,
                       replays/, package/**}, every file schema-checked (bad file = no start) · app.py: eval/blind sealed
                       until ANALYZED (409), unknown id 403, createReplay → injected KG-20 engine (none: 503, PLANNED) ·
                       export.py: deterministic zip + SHA256SUMS, refuses truth keys in any snake/kebab/camel spelling, SLCANARY- and held-out campaigns
src/sl_eval/bakeoff/   KG-10 bake-off driver (PROTOCOL.md): select → scenarios.txt (fixed rule, dev only; the KG-17 pilot
                       is drawn after it and may overlap it, P2 option c) · render → one off/3-repeat campaign per candidate
                       profile (profile_sha256 pinned) · results → results.md + selection rule (feasibility/cost only;
                       test_KG_10_results_never_read_* bans harm/violation fields)
src/sl_eval/prereg/    KG-16 freeze: collect F2 inputs, refuse while unfinished, write frozen/<date>/, verify_live
```
Commands: `uv run pytest packages/evaluation/tests` (KG-21) · `SL_EVAL_OPERATOR_TOKEN=… uv run uvicorn --factory sl_eval.api.app:from_env --port 8090` (SL_RESULTS_DIR) · `uv run python -m sl_eval.api.export experiments/results/<id>` · `make test-eval` · `make bakeoff-select` · `make bakeoff-render PROFILES=…` · `make bakeoff PROFILE=…` (Kunal) · `make bakeoff-results PROFILES=… TOOLS=SIMULATED|LIVE` · `make pilot` · `make campaign CFG=… SHARD=1/2` · `make campaign-merge CAMPAIGN=…` · `make manifest-check CAMPAIGN=…` · `make analyze CAMPAIGN=…` · `make replay RUN=… MODE=action|live`
- The grader never treats agent narrative as evidence; ORACLE_MISMATCH is reported, never auto-fixed.
- Rules: docs/rules/experiment-integrity.md.
- Stats (KG-19): `make analyze CAMPAIGN=<dir>` regenerates every number/figure; a second run is byte-identical. The registered H1
  fit is `make analyze-glmer` (pinned R image); without it H1 is PROVISIONAL. Never analyse eval/blind from an agent
  session (the CLI refuses). `python -m sl_eval.stats simulate` writes SIMULATED fixtures only.
- Prereg freeze (KG-16): an AI agent runs `make prereg-freeze DRY_RUN=1` only; the real freeze refuses in an agent session, without a TTY and the typed date. The dry run never opens data/generated/{eval,blind}/** (HASHES.txt is the only held-out-adjacent file hashed).
- Frozen-dir history check (`tests/kit/test_kg_16_frozen.py::history_problems`) needs full git history: CI's kit job checks out with `fetch-depth: 0`, and a shallow clone fails the check instead of passing it (review #137 M1).
- Replay (KG-20): an AI agent replays dev units only; `mode` is required on every output and modes are never compared; runner-observed streams are refused for campaign analysis; rule (c) uses the unit's OM-32 export `decisions.jsonl` (only `proposed_action` entries replay; each entry is schema-checked; last seq must equal manifest `counters.decision_entries`; a digest without payload refuses; a payload-less guard/binding/schema refusal is skipped for both purposes; for rule (c) a `no_payload` write at policy/ledger/routed refuses).
- Runner (KG-15): proposals come from the OM-32 decision-log export when served (`proposal_source: decision_log`, unit `decisions.jsonl`; pages schema-checked; history_incomplete → FAILED_INFRA; a payload-less write that isn't a pre-schema refusal (guard/binding/schema, no digest; counted in proposals_observed_schema_invalid), or an observed/export mismatch → DECISION_EXPORT_OBSERVED_MISMATCH), else `runner_observed`. No AI agent starts an eval/blind campaign (guard.py refuses agent sessions); never read experiments/runs/<eval|blind campaign>/.
- Supervisor preflight (KG-15, #208 review): a campaign with a monitor/full arm on the http stack first runs one throwaway monitor run on the contract minimal world (one ESCALATE + `:end-check`, ns retired). supervisor_gap, a refused write or no end-check route → CampaignAbort `SUPERVISOR_NOT_WATCHING` before any unit. Fake stack: off unless `Options(supervisor_preflight=True)`.
- Profile arms (KG-15 + KG-10): an llm arm with `model.profile` (e.g. `frontier-claude`, `hosted-openweight`) builds its client from experiments/models/profiles.toml (Anthropic adapter for an `anthropic` backend); keys come from env only, a priced profile needs `<campaign>/spend/<profile>.json` and its cap is checked before any call (unset cap = config abort); the spend is recorded even when a run raises.
- Supervisor I9 (KG-15 after #183, review #193): campaign config `supervisor_i9: live | not_evaluated` is a DECLARATION, recorded as manifest `supervisor.i9_declared` (n/a for off), never as an observation. Until a contracted signal reports the supervisor's real I9 mode (Om, option (a); `supervisor.i9_observed`), every monitor/full unit carries flag `i9_not_evaluated` (EXPLORATORY for I9, not an exclusion) and every confirmatory campaign with monitor/full arms is refused (`config.I9_OBSERVED_SIGNAL`). Backstop: `stats.load_campaign` refuses a confirmatory eval/blind campaign with any monitor/full unit whose `i9_observed` != live or that carries the flag.
