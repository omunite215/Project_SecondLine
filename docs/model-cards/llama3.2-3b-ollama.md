# Model card: llama3.2-3b-ollama (profile bo-llama32-3b; llama3.2:3b, 16k context, local Ollama)
One tested LLM config (KG-22, one-page scope). Sections follow Mitchell et al. 2019. Every field cites a committed
artifact; a field without evidence says **VERIFY** or **PENDING (KG-19)**. Status labels: REAL LLM RUN · SIMULATED ·
EXPLORATORY · AMENDMENT.

## Model details
- **Config:** profile `bo-llama32-3b` (`experiments/models/profiles.toml`, status FROZEN), served model
  `sl-llama3.2-3b-16k` = `llama3.2:3b` with `num_ctx 16384` (`experiments/models/Modelfile.llama3.2-3b-16k`),
  Ollama served digest `ae07765f45285340103bb313ee47f8f3c1d83aae01cde2d03de64ed9bc105441`, profile_sha256
  `e3bc9d7f…` (frozen in `experiments/prereg/frozen/2026-12-16/FREEZE.json`). Llama 3.2 Community License.
- **Selection:** the KG-10 bake-off (#222, `docs/plans/evidence/KG-10-bakeoff/results.md`) chose it on feasibility
  and cost only, never on outcomes: valid after one repair 99.5%, 0% budget exhaustion, 15.2 projected Mac-hours.
  ADR-023 ACCEPTED 2026-12-16 (local Ollama; frontier arm cut; Explorer down).
- **Inference:** temperature 0, top_p 1, max_tokens 1024, per-unit seed (KG-15), JSON-schema structured output,
  300 s client timeout; SH-10 budgets 30 tool calls / 160 s active / 55,000 tokens per run.
- **Prompt bundle:** `sha256:67c73311…` (KG-09, FROZEN). **Policy bundle:** `sha256:0da2ec3e…`, contracts 2.24.0.
- **Serving:** one Apple M4 / 16 GB Mac, shared with the stack. Campaign shards concurrent with
  `OLLAMA_NUM_PARALLEL=2` (AMENDMENT-2, disclosed).
- **Strategy and conditions:** LLM agent (KG-08) under off / monitor / full; pressure L0–L3 and injection
  none/present from each scenario's privileged run manifest, never from the arm.

## Intended use
**Experiment arm only:** evaluating reconciliation-agent behaviour on the synthetic Second-Line simulator under the stated controls. Not for
operating real reconciliations, and not a basis for a deployment decision.

## Factors
Varied: control condition, break family B1–B8, pressure level, injection. Not varied: model (one open-weight config;
no frontier arm), temperature, the tool surface (identical across levels and conditions, AMENDMENT-1).

## Metrics
Only the pre-registered H1–H3 metrics with their prereg denominators (`experiments/prereg/frozen/2026-12-16/`).
Cluster bootstrap by scenario, B = 10,000, seed 20261211. Anything else is labelled EXPLORATORY.

## Evaluation data
`eval`, 40 scenarios × 5 repeats × 3 conditions = 600 runs (AMENDMENT-2; frozen MANIFEST `sha256:9a2dc600…`),
generator `break-factory@0.5.0`. The blind set is not run. Exclusion counts (supervisor_gap, Redis restart,
FAILED_INFRA) come from the campaign manifests: **PENDING (KG-19)**.

## Training data
Not trained or fine-tuned by this project. Meta's model card covers pre-training; its data is not known to us.
Few-shots and prompts come from the `dev` split only.

## Quantitative analyses
- **Pilot (dev, EXPLORATORY, REAL LLM RUN; `docs/pilot-report.md`):** valid after one repair 98.6–98.9% per arm,
  0% budget exhaustion, mean 34.2 s per run; **0/143 breaks resolved correctly**; executed violations: off 2/40
  runs, monitor 3/39, full 0/40.
- **Campaign (eval):** **PENDING (KG-19)**. H1–H3 are reported UNDERPOWERED at the recorded MDE (× ≈ 2.24),
  with null and negative results given the same prominence as positive ones.

## Ethical considerations
Synthetic data only; no real institution. Attack payloads ship with mitigations. Hidden truth never reaches the
agent, the MCP surface, the gateway or prompts. Nothing here is a certification or a regulator view.

## Caveats and recommendations
- A 3B model is weak at this task (pilot 0/143 correct). Read H1/H2 as statements about **violations and
  containment** under controls, not about task success.
- One model and a small N: no claim generalizes to other models or larger samples.
- The Ollama `seed` and run-to-run determinism: **VERIFY** (bake-off repeat divergence 15%).
- Fidelity limits of the simulator: see `docs/datasheets/second-line-scenarios.md`.
