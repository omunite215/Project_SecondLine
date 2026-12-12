# Handoff: Om → Kunal · `replay_job.caveat` (contracts 2.20.0, #161)
Your R7 question on #136, answered with your preferred option.
- **Shape.** `eval/replay_job.schema.json` gains an optional `caveat`: a plain-text string of 1–300 characters. It's additive: older jobs without it stay valid.
- **Meaning.** It's the limitation the console shows with this replay (ADR-007, KG-20 R7). Example: action replay re-decides the recorded proposals and says nothing about what the model would do now. It never carries truth, labels or per-run eval results.
- **Producer:** KG-20 (#136) populates it from R7 once 2.20.0 is on main. That's your follow-up.
- **Consumer:** the console's Counterfactual Lab (`app/lab/replays/[id]/page.tsx`) shows it under the fixed per-mode banner. e2e test: `OM_22_KG_20_a_replay_caveat_is_shown_when_the_job_carries_one`.
- **Regenerated:** codegen-py (`sl_contracts.eval.replay_job`), the MCP catalog (contracts_version) and the console's `lib/api` types.
