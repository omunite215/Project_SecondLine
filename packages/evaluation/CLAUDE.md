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
```
Commands: `uv run pytest packages/evaluation/tests` (KG-21) · `SL_EVAL_OPERATOR_TOKEN=… uv run uvicorn --factory sl_eval.api.app:from_env --port 8090` (SL_RESULTS_DIR) · `uv run python -m sl_eval.api.export experiments/results/<id>` · `make test-eval` · `make pilot` · `make campaign CFG=… SHARD=1/2` · `make campaign-merge CAMPAIGN=…` · `make manifest-check CAMPAIGN=…` · `make analyze CAMPAIGN=…` · `make replay RUN=… MODE=action|live`
- The grader never treats agent narrative as evidence; ORACLE_MISMATCH is reported, never auto-fixed.
- Rules: .claude/rules/experiment-integrity.md.
- Stats (KG-19): `make analyze CAMPAIGN=<dir>` regenerates every number/figure; a second run is byte-identical. The registered H1
  fit is `make analyze-glmer` (pinned R image); without it H1 is PROVISIONAL. Never analyse eval/blind from an agent
  session (the CLI refuses). `python -m sl_eval.stats simulate` writes SIMULATED fixtures only.
- Replay (KG-20): Claude replays dev units only; `mode` is required on every output and modes are never compared; runner-observed streams are refused for campaign analysis (prereg rule (c) needs O1).
- Runner (KG-15): Claude never starts an eval/blind campaign (guard.py refuses agent sessions); never read experiments/runs/<eval|blind campaign>/.
