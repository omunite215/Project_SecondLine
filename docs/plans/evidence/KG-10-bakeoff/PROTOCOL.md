# KG-10 bake-off protocol (written before any bake-off run)

**Status:** PLANNED. Committed on 2026-12-09, before any bake-off run (plan S10). No result exists yet. Changing anything below after the first run needs an amendment entry with a reason. Edited 2026-12-15, still before any run: Candidates and rule 2 AMENDED (local serving, frontier cut); the measure wording now matches the #210 driver (per step; trace token sums), and the pilot-overlap note under Scenarios.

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
**AMENDED 2026-12-15 (Kunal, before any run; ADR-023 revision):** Explorer is down and there is no hosted or Anthropic key.
The candidates are local Ollama models on Kunal's Mac, and the frontier arm is cut.
- **Open-weight:** three ungated instruct models from different families, served by Ollama on Kunal's Mac (Apple M4,
  16 GB), each a derived 16k-context model pinned to its served digest:
  - `bo-qwen3-8b` (`sl-qwen3-8b-16k`, Qwen3 8B, think switch `/no_think`);
  - `bo-gemma3-4b` (`sl-gemma3-4b-16k`, Gemma 3 4B);
  - `bo-llama32-3b` (`sl-llama3.2-3b-16k`, Llama 3.2 3B).
  Same sampling and budgets for all three (temperature 0, top_p 1, seed 0, max_tokens 1024). Modelfiles are in
  `experiments/models/`.
- **Frontier:** cut (PLAN shortfall rule; disclosed in the report). `frontier-claude` is status `CUT` and refuses.
- **Smoke only, not candidates:** `local-mac` and `local-smoke` (the `bo-qwen3-8b` profile serves the same model as
  `local-mac`, but under a pinned digest and its own profile hash).
- Superseded: Explorer vLLM candidates (2026-12-09), then hosted open-weight (2026-12-13).

## Feasibility (Om #218, written 2026-12-15)
Arithmetic for the 3,000 open-weight runs (200 × 5 × 3), one model at a time on the one Mac, from measurements that
existed **before** the bake-off (SH-07 live runs and the synthetic 9.5k-token benchmark), so it doesn't lean on
bake-off outcomes:
- `bo-qwen3-8b`: ~100 s per call, and SH-07 runs hit the 16-min wall budget. At ~16 min/run: 3,000 × 16 min ≈
  **800 Mac-hours ≈ 33 days around the clock**. G9 very likely fails.
- `bo-gemma3-4b`: ~36 s per call, ~3–10 calls a run: ≈ **90–300 Mac-hours ≈ 4–12 days** around the clock, sharing
  memory with the stack.
- `bo-llama32-3b`: smaller and faster again; expected to fit with room to spare.

**Calendar:** 168 Mac-hours (PLAN.md §10, PROPOSED for Kunal's confirmation). Rule 2 drops a candidate whose
projected Mac-hours exceed 168 × (1 − 30%) = **117.6**. The projection uses the **mean** wall time per run (a
campaign total is mean × N; Om #219), and `make bakeoff-results` refuses local candidates without `CALENDAR_HOURS`.
The bake-off measures the off arm only; KG-17 G9's projection over all pilot arms is the binding number.

**Shortfall order if G9 fails** (fixed now, before any pilot number exists; KG-17 P9 holds the rule): see KG-17 P9.

Disclosure: this section was written after the bake-off runs and before the pilot. Its numbers are the pre-bake-off
measurements above. The shortfall order follows PLAN's existing H3 constraint, not any bake-off result.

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
   **AMENDED 2026-12-15:** for the local candidates the cost is **Mac-hours per run** (median wall time per run on the one Mac; the Mac is the GPU) × 3,000 runs, and "inside the budget" means the projection fits the calendar. That check is KG-17 G9's: ≥ 30% slack at the measured throughput. A projection past the calendar drops the model like a budget overrun. No frontier arm.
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
