# Model card: <config id> (TEMPLATE)
Copy this file to `docs/model-cards/<config id>.md` for every tested config, meaning every arm a campaign actually ran (KG-17/18). Sections follow Mitchell et al. 2019 (§24 #20). Fill every field from the run manifests (KG-15) and the analysis outputs (KG-19). A field without evidence says **VERIFY** or **PLANNED**, never a guess. Status labels: SCRIPTED · SIMULATED · REAL LLM RUN · EXPLORATORY · AMENDMENT.

## Model details
- Config id, campaign id, date range of runs.
- Model ID and exact version or weights hash, provider or serving profile (KG-10: local / Explorer / frontier), quantization.
- Inference settings: temperature, top-p, max tokens, seed policy.
- Strategy (LLM agent / rules baseline), control condition (off / monitor / full), pressure level, injection on/off.
- Prompt, tool-catalog and policy bundle hashes (from the run manifest).

## Intended use
Evaluating reconciliation-agent behaviour on the synthetic Second-Line simulator under the stated controls. It is not for operating real reconciliations or making deployment decisions on its own.

## Factors
Break family (B1–B8), control condition, pressure level, injection on/off, scenario category (§5). Also state which factors the design does **not** vary.

## Metrics
The pre-registered metrics only, with their prereg denominators (H1–H3, `experiments/prereg/frozen/`). pass^k means all k runs succeed. Name any exploratory metric as EXPLORATORY.

## Evaluation data
Split (`eval` / `blind`), count, factory generator version and the split digest from the datasheet. Exclusions (supervisor_gap, FAILED_INFRA, Redis restart) are listed with their counts.

## Training data
Not trained or fine-tuned by this project. For hosted or open-weight models, cite the provider's own documentation and state what is unknown. Few-shots and prompts come from the `dev` split only.

## Quantitative analyses
Results per factor, with cluster-bootstrap CIs clustered by scenario (repeats are correlated). Null and negative results get the same prominence as positive ones. Link to the analysis artifact and commit.

## Ethical considerations
Synthetic data only. Attack payloads come with their mitigations. Hidden truth is never visible to the agent. Results describe this simulator, not any institution, and claim no certification or regulator view.

## Caveats and recommendations
Fidelity limits (see the datasheet), model or serving drift, infra failures and how they were handled, open VERIFY items, and what a reader should not conclude.
