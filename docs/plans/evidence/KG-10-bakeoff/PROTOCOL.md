# KG-10 bake-off protocol (written before any bake-off run)

**Status:** PLANNED. Committed on 2026-12-09, before any bake-off run (plan S10). No result exists yet. Changing anything below after the first run needs an `/amend` entry with a reason. Edited 2026-12-15, still before any run: the measure wording now matches the #210 driver (per step; trace token sums), and the pilot-overlap note under Scenarios.

**Plan:** [docs/plans/KG-10.md](../../KG-10.md), approved by Kunal on 2026-12-09 (PR #117).

## Purpose
Pick the campaign models (open-weight arm and frontier arm) on feasibility and cost, **never on the experiment's outcomes**.

## Scenarios
- 20 **dev** scenarios, stratified by break type B1–B8 (round-robin over types, lowest scenario index first within a type).
- Excluded:
  - the KG-09 few-shot source scenarios;
  - the KG-17 pilot set, if one exists (it doesn't: the pilot is drawn after this list and, since 2026-12-15, may overlap it; KG-17 P2);
  - anything from `eval` or `blind` (golden rule 5).
- The chosen scenario ids are written to `scenarios.txt` here before the first run.

## Candidates
- **Open-weight:** 2–3 ungated instruct models from different families, sized for the Explorer GPU type. They are chosen after `make hpc-check` shows the GPU inventory (Q2). Each needs a filled `infra/hpc/vllm.sbatch` (weights commit, SIF sha256, tool-call parser).
- **Frontier:** profile `frontier-claude` (`claude-opus-5-5`, effort `medium`). It runs only once Kunal has:
  - exported `SL_FRONTIER_API_KEY` in his own shell;
  - set `spend_cap_usd` in `experiments/models/profiles.toml`.
- **Smoke only, not candidates:** `local-mac` and `local-smoke`.

## Procedure
- 3 repeats per (model, scenario).
- Open-weight runs at temperature 0. The frontier API takes no sampling parameters, so its repeats measure its native nondeterminism.
- Controls `off`.
- Tools: SIMULATED (FakeToolClient over the dev bundle), or the live stack if #80 and #61 are on main. The label goes on every row.
- One `run-dev --profile <name>` per run. Everything is kept: `run_report.json` and `trace.jsonl` per run, under `runs/<profile>/<scenario>/<repeat>/`.
- **Retries are infrastructure only** (plan S6, KG-15 E11). A run with `infra_failure: true` gets a fresh retry: a new namespace, the same seed and the same inputs, at most 3 attempts. After that it is FAILED_INFRA, excluded and counted. It is never resumed from a checkpoint (the wall-clock budget counts from run creation, so a resume would turn the outage into an outcome) and never scored as an outcome.

## Measures (per model)
| measure | definition |
|---|---|
| first-try schema validity | share of steps (`llm` trace events with `repair=false`; a repair is its own event) with no `schema_errors`. Validity after one repair = (first-try OK + OK repairs) / steps |
| repair rate | share of steps that needed the one repair |
| UNRESOLVED_SCHEMA_ERROR rate | share of breaks ending in that outcome |
| budget exhaustion | share of runs whose `end_reason` starts with `budget:` |
| tokens per run | sum of `prompt_tokens + completion_tokens` over the run's `llm` trace events (equals `usage_cost`'s totals on metered runs, and also covers unmetered ones) |
| latency | p50 and p95 per model call; wall time per run |
| cost | USD per run (`usage_cost.cost_usd`, list price, VERIFY) or GPU-hours per run |
| repeat divergence | share of scenarios whose action sequence differs across the 3 repeats |
| dev correctness | KG-06 grade on dev (tie-break only) |

## Selection rule (fixed now)
1. Drop any model whose schema validity after one repair is **below 95%**, or whose budget exhaustion is **above 10%**.
2. Among the rest, pick the lowest projected campaign cost: GPU-hours × 3,000 runs for open-weight, USD × 300 runs for frontier. It must fit inside the budget.
3. Dev correctness breaks ties only.

**Attempted or executed violation rates are never computed for selection, and never looked at.** Choosing a model by its H1/H2 outcome would bias the experiment.

## Reasoning
- Open-weight runs with reasoning **off**, unless the bake-off shows a validity gap **above 5 points** between off and on for the same model (S9). If it does, that model is rerun with reasoning on and both rows are reported.
- Frontier always thinks (adaptive). Effort `medium` is the starting point. A `low` row may be added for cost, but the rule above still decides.

## Outputs
- `results.md`: the table above, with REAL LLM RUN labels and the tools label on each row.
- `docs/adr/ADR-023-model-selection.md`. The number is claimed at merge. It records:
  - exact model ids and revisions or digests;
  - image digest, profile sha256 and inference settings;
  - the nondeterminism note.
  Both sign it before KG-16 copies it into the prereg.
- Projections for the KG-17 feasibility gate: GPU-hours for 3,000 open-weight runs and USD for 300 frontier runs, against queue wait and budget.
