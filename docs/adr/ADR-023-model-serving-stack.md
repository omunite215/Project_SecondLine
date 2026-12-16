# ADR-023: Model serving stack and campaign model selection
Status: ACCEPTED 2026-12-16. Revision 2026-12-15 (local serving, frontier cut): om ☑ (2026-12-16, after r5 on #231) kunal ☑ (2026-12-16, (via Claude on Kunal's instruction)). Superseded sign-off: om ☐ kunal ☑ hosted serving stack 2026-12-13. Model choice open until the KG-10 bake-off
Date: 2026-12-13 · Resolves: §25 U2 (exact model ids, revisions and settings), §7 serving · Tasks affected: KG-10, KG-17, KG-18, KG-16 (freeze inputs), SH-10, SH-19

## Context
KG-10 planned the open-weight campaign arm (3,000 runs) on vLLM on Northeastern's Explorer HPC, with a local Ollama
model for smoke runs and an Anthropic frontier arm (300 runs). Explorer has been **down since 2026-12-13 with no
ETA** (SH-19 blocked). Om proposed on #173 (merged as PROPOSED) that the open-weight arm run on a hosted
open-weight API meanwhile. The serving stack sits behind H1–H3, the KG-10 selection protocol and the spend cap, so
it is a joint experiment-integrity decision.

## Options
1. **Wait for Explorer.** Keeps the planned stack; KG-10, KG-17 and KG-18 stay blocked for an unknown time.
2. **Hosted open-weight API (OpenAI-compatible).** Same model families, no GPU queue; costs money (under Kunal's
   cap), and providers can re-point aliases or ignore `seed`, so pins and records must be explicit.
3. **Laptop models only.** Too slow and too small for the campaign (PLAN: laptops are smoke only).

## Decision
**Option 2, signed by Kunal 2026-12-13** (docs/plans/KG-10.md), with these binding conditions:
1. **Immutable model revision/date only.** A moving alias (`latest`, `stable`, `current`, `default`, `preview`)
   refuses in the profile loader (`sl_agent.llm.profiles`) and in `scripts/serving_manifest.py --hosted`.
2. **Recorded per model:** provider, model id, revision/date, sampling settings, seed support (VERIFY per provider),
   max context and tool-call / structured-output mode, in `experiments/manifests/serving.json` and in this ADR.
3. **Spend under Kunal's cap.** Profile `hosted-openweight` ships with `spend_cap_usd = ""` and refuses to run until
   Kunal sets it. Endpoint and key come from env names (`SL_HOSTED_OPENWEIGHT_BASE_URL`,
   `SL_HOSTED_OPENWEIGHT_API_KEY`) set in Kunal's own shell, never through Claude or a file.
4. **One confirmatory serving stack, fixed at the KG-16 freeze.** Any later switch, including back to Explorer, is an
   AMENDMENT, never a mid-campaign switch.
5. **Latency:** hosted latency is not comparable to Explorer. H2(3) measures the gateway on-path span, not the model,
   so it is unaffected; SH-10 sets model-call timeouts from the hosted pilot.

**Model choice: PROPOSED.** The KG-10 bake-off (`docs/plans/evidence/KG-10-bakeoff/PROTOCOL.md`, unchanged apart
from hosted candidates) picks the campaign model(s). This ADR moves to ACCEPTED when the table below is filled from
the bake-off and both boxes are ticked.

| Arm | Provider | Model id | Revision/date | Sampling | Seed support | Max context | Tool-call mode |
|---|---|---|---|---|---|---|---|
| open-weight (Ollama on Kunal's Mac, rev. 2026-12-15) | Ollama (local) | **`sl-llama3.2-3b-16k`** (profile `bo-llama32-3b`; FROM `llama3.2:3b`, `experiments/models/Modelfile.llama3.2-3b-16k`); bake-off pick 2026-12-15, ACCEPTED 2026-12-16 (☑☑) | served digest `sha256:ae07765f45285340103bb313ee47f8f3c1d83aae01cde2d03de64ed9bc105441`, pinned in the profile (profile_sha256 `e3bc9d7f…` since status FROZEN at acceptance; the pilot ran the identical model and settings under the PLANNED-status hash `3010d1ec…`) | temperature 0, top_p 1, seed 0, max_tokens 1024 | VERIFY (Ollama passes `seed`; bake-off repeat divergence 15.0%, so not bit-reproducible) | 16,384 | JSON-schema structured output |
| frontier (`frontier-claude`) | CUT 2026-12-15 | n/a | n/a | n/a | n/a | n/a | n/a |

## Revision 2026-12-15: local Ollama serving, frontier arm cut (ACCEPTED, om ☑ kunal ☑)
Kunal's decision in session, 2026-12-15, before any bake-off run. He ticks this box himself; Claude doesn't tick ADRs.
- **Why:** Explorer is still down, and Kunal has no hosted-provider or Anthropic API key. Option 2 can't start, and
  option 1 has no date.
- **Open-weight arm → option 3, local models on Kunal's Mac** (Apple M4, 16 GB; Ollama, OpenAI-compatible endpoint,
  JSON-schema structured output). The bake-off candidates are three families, each a derived 16k-context model pinned
  to its served digest (profiles `bo-qwen3-8b`, `bo-gemma3-4b`, `bo-llama32-3b`). Condition 1 becomes "digest pin":
  a served digest that differs from the profile refuses (`sl_agent.llm.factory`). Condition 3 (spend cap) doesn't
  apply: the arm costs no money.
- **Capacity is the open risk, and the pilot decides it.** This ADR's option 3 entry called laptops "too slow and too
  small", and that is still the risk. Local benchmark (a synthetic ~9.5k-token prompt straight to Ollama, not an agent
  run): about 100 s per call for qwen3:8b and about 36 s for gemma3:4b. SH-07's two agent runs on this Mac with qwen3:8b
  hit the 16-minute wall budget. The bake-off's rule 1 (≤ 10% budget exhaustion) and rule 2 (Mac-hours × 3,000 within
  the calendar) and KG-17 G9 measure it properly. If G9 fails, the PLAN shortfall rule applies before any eval run.
- **Frontier arm cut** (PLAN shortfall rule: cut frontier before repeats). The study is open-weight only, and the
  report discloses the cut. H1–H3 are open-weight by design (KG-19 S5), so no hypothesis changes. Profile
  `frontier-claude` is kept with status `CUT` so old manifests still resolve; its cap stays unset, so it refuses to run.
- Condition 4 is unchanged: one confirmatory stack, fixed at the KG-16 freeze. Explorer's return before the freeze is
  an AMENDMENT. Condition 5 is unchanged, and SH-10 sets model-call timeouts from the local pilot.

### Bake-off result 2026-12-15 (REAL LLM RUN, dev, EXPLORATORY)
[results.md](../plans/evidence/KG-10-bakeoff/results.md), with `CALENDAR_HOURS=168` (PLAN §10, PROPOSED):
- **`bo-llama32-3b`: selected.** 60/60 units, valid after one repair 99.5%, budget exhaustion 0.0%, mean 18.3 s/run, so
  a projected **15.2 Mac-hours** for 3,000 runs (limit 117.6).
- `bo-gemma3-4b`: eligible, projected 81.7 Mac-hours, not the lowest.
- `bo-qwen3-8b`: dropped by rule 1 (90.9% valid after repair; 14.3% budget exhaustion) on **7 of 60 units**.
  **Deviation:** Claude stopped this run at 7/60 to free the Mac for the pilot. The pick can't change: the
  remaining 53 runs would need to be faster than llama's (mean 18 s, against qwen's 628 s so far) for qwen to rank
  first on rule 2. The runner resumes the shard (`make bakeoff PROFILE=bo-qwen3-8b`) if anyone wants the full row.
- Selection used feasibility and cost only, never violation or harm outcomes (PROTOCOL; a test pins it).
- The **pilot measures G9** over all arms. If it fails, KG-17 P9's shortfall order applies.
Om's and Kunal's boxes above stay ☐. Each ticks their own. Om ticks after the pilot report shows G1/G2 and the per-arm action mix (EXECUTED / ESCALATED / refused), so H1 has events to compare (Om, 2026-12-16). **Om ☑ 2026-12-16:** the pilot report (#231) shows G1/G2 and the per-arm action mix, and r5 (`cmp_pilot-dev-rules-full-r5`, stack `b84138be` + #247) shows full executing every correct action off does, with 0 FAILED_ERROR and I9 live.

## Consequences
- KG-10: profile `hosted-openweight` (PLANNED, capped, env-only endpoint and key); mutable-alias refusal with tests
  (`test_KG_10_hosted_*`, `test_KG_10_serving_manifest_refuses_mutable_aliases`). Explorer S4/S5 on hold; don't run
  `make hpc-*` while Explorer is down.
- KG-17: P5 and the pilot template point at the hosted profile; the model stays `PLANNED-adr-023` until this ADR is
  ACCEPTED, so preflight refuses until then.
- KG-16: the serving manifest and this ADR's table are freeze inputs.
- Risk: provider-side changes. Mitigated by immutable revisions, the recorded manifest and the AMENDMENT rule.

## Verification
- The profile loader and serving manifest refuse a mutable alias (tests above).
- The bake-off results and the serving manifest name the same immutable revision as this ADR's table.
- The KG-16 freeze hashes the serving manifest and the profile file.
