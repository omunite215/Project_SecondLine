# ADR-023: Model serving stack and campaign model selection
Status: PROPOSED (om ☐ kunal ☑ serving stack 2026-12-13; model choice open until the KG-10 bake-off)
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
| open-weight (`hosted-openweight`) | PLANNED | PLANNED | PLANNED | PLANNED | VERIFY | PLANNED | PLANNED |
| frontier (`frontier-claude`) | Anthropic | PLANNED (bake-off) | n/a (versioned model id) | adaptive thinking, effort per bake-off | n/a | PLANNED | JSON-schema structured output |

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
