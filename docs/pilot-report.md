# KG-17 pilot report

**Status:** EXPLORATORY, dev split only. No hypothesis is tested here. Run 2026-12-15/16 on Kunal's Mac (Apple M4,
16 GB, Ollama). Owners: kunal ☐ om ☐ (each ticks their own).

**Labels used below:** **REAL LLM RUN** (llama3.2:3b via Ollama), **SIMULATED** (deterministic rules arm, KG-07),
**SCRIPTED** (KG-06 oracle drivers, offline record).

**Model:** `bo-llama32-3b` = `sl-llama3.2-3b-16k`, served digest `ae07765f…`, profile_sha256 `3010d1ec…`; temperature 0,
top_p 1, max_tokens 1024, per-unit seed (KG-15). This is the KG-10 bake-off pick (#222). ADR-023 is still PROPOSED
(om ☐ kunal ☐).

**Prompt bundle:** `sha256:743cde83…` (KG-09 freeze candidate).

**Scenarios:** 20 dev scenarios from `make pilot-draw` (seed 1717,
`experiments/campaigns/pilot/pilot-dev.scenarios.txt`):
- 8 are shared with the bake-off list. That's the minimum the P2 constraints allow (KG-17 P2 amended, #217).
- The other 12 are the non-shared set, reported separately for G1/G2.

## 1. What ran

| Campaign | Arms × repeats | Units | Config hash | Label |
|---|---|---|---|---|
| `cmp_pilot-smoke` (step 2, excluded) | off/monitor/full × 1, 2 scenarios | 6 GRADED | `7ba9cf5b…` | REAL LLM RUN |
| `cmp_pilot-dev-llm` (2 shards, merged) | off/monitor/full × 2 | 120 | `6b7e4e8e…` | REAL LLM RUN |
| `cmp_pilot-dev-llm-rerun1-{4vhj,qpbm,israz}` | only the (scenario, arm) pairs that had FAILED_INFRA | 12 | `f0f3c7c7…` / `9a03e87d…` / `7107d28a…` | REAL LLM RUN |
| `cmp_pilot-dev-rules` (first run, kept) | off × 1 | 20 | `def4cde6…` | SIMULATED |
| `cmp_pilot-dev-rules-r2` | off × 1 | 20 | `803c39d1…` | SIMULATED |
| `cmp_pilot-dev-scripted` (2 shards) | full × 1, one per break type | 8 | `fed420b9…` | SCRIPTED |

- `make manifest-check` passes on every campaign above.
- Raw results stay in `experiments/runs/` (gitignored).
- The measures come from the unit directories. The script is described in §8.

**Re-run rule.** It was fixed and written into the re-run configs before the re-runs ran (KG-17 P9). A re-run result
replaces the original only where the original unit was FAILED_INFRA. Re-runs of originally graded units are discarded;
there was one (`ow-monitor / scn_IsRAZRsMQdlV / repeat 1`). No graded outcome was re-rolled.

## 2. What the pilot found and fixed (before the freeze; P10)

| # | Finding | Effect in the pilot | Fix | Status |
|---|---|---|---|---|
| F1 | Ollama aborts a looping generation with HTTP 500 "token repeat limit reached". The client treated it as infrastructure: it retried, raised ModelUnavailable, and the unit became FAILED_INFRA with retries reusing the same seed. | 7 units FAILED_INFRA (all of `scn_4vhj…`; one `scn_IsRAZ…` unit) | Treated as model output: an empty reply goes through the schema check plus one repair and counts against G1 | #223 merged |
| F2 | In off/monitor (no validators), a model-invented `trade_id` reached `BookingCorrectionHandler`. Its `.single()` threw, and the catch-all answered 503 "outcome unknown". | 4 units FAILED_INFRA (`scn_Qpbm…` off + monitor) | Typed 422 DOMAIN_INVALID | #227 merged |
| F3 | The runner's `rules` strategy was a stub ("PLANNED, not built yet"). | Rules arm 20/20 FAILED_ERROR | `RulesStrategy` wired through the tool port | #224 merged |
| F4 | The rules reader required `state_version >= 1`. The ledger starts at 0 (`common.schema.json` minimum 0). | Rules arm 20/20 graded but `UNRESOLVED_TOOL_ERROR:malformed`, 0 writes | Accept 0 | #230 merged |
| F5 | An idempotent resend after a supervisor refusal (RETRYABLE_UNAVAILABLE) produced two decision-log proposals with one `action_id`, and the grader refused the record. | 1 re-run unit NOT_GRADED | Collapse identical resends to the latest answer | #229 merged |
| F6 | **Redis restart signal (KG-15 O3) was not contracted.** `HttpStack.health()` answered None by design. | Every live pilot unit excluded as `redis_restart_unknown` | **O3 decided 2026-12-16** (ADR-014 Addendum F): gateway `GET /v1/redis-epoch` (Om, #235); runner reads it (#236) | #235 + #236 merged; live-checked |
| F7 | Rules arm under **full** (Om's check that full lets correct actions through): 7/20 correct actions denied INSUFFICIENT_EVIDENCE: INTERNAL_BOOKING required on breaks with **no trades** (CA, FX) and on a MISSING_TRADE escalation | Full looked safer than it is (it blocked legitimate work) | ADR-017 Addendum A: no INTERNAL_BOOKING when the break has no trades; ESCALATE needs no kinds (I6) | #237 merged (Om); FX + escalation now commit |
| F8 | The scripted reviewer route (`ledger.approvals.scripted-checker.enabled`) was off on every compose stack | Held actions in full could never be approved (2/20 FAILED_ERROR) | `make up PROFILES="… experiment"` overlay | #237 merged (Om) |
| F9 | The runner's scripted `checker_id` `usr_scripted_reviewer` broke the contract `opaque_id` pattern | Every scripted approval answered 422 (3/20 FAILED_ERROR) | `usr_scriptedreviewer` + a contract test on the decision body | #243 merged |
| F10 | After APPROVED, both agents verified instead of **re-proposing** (ADR-021 Execute); the fake tool client committed on APPROVED, hiding it | In full, no approved action ever executed (r4: 4 approved, 0 committed) | Re-propose once with fresh ids/same digest; fake models ADR-021 | #242 merged |
| F11 | `CorporateActionValidator` checks `ledger.corporate_actions`, which no loader fills; the agent's `read_corporate_actions` serves events from CA_NOTICE evidence | **Every CORPORATE_ACTION in full denied DOMAIN_INVALID** (r4: 4/4) | Ledger: validate against the notices the read tool serves, or load the table (Om) | #245 merged (Om) |

Other things that changed during the pilot, all disclosed:
- **Before ADR-023 acceptance.** The pilot ran before ADR-023 was ACCEPTED (KG-17 "Starts when" not fully met), on a
  local run branch with the templates pointed at `bo-llama32-3b`. Those template changes are in this PR.
- **Smoke model.** The smoke ran on the campaign model, not qwen3:8b.
- **Stack rebuilt for the re-runs.** It picked up #220 (OM-35 ledger: the `i9_unobserved` flag, which is not a
  refusal) and the F2 fix. The original 120 units ran on the earlier ledger.
- **Supervisor refusal after the restart.** Right after the restart the supervisor watch was briefly unhealthy: 1
  supervisor refusal in a re-run unit (the F5 case).

## 3. Gate table (P8)

Values are per arm after the re-run rule, with the originals in brackets. Units: off 40, monitor 40 (39 graded), full 40.

| Gate | Threshold | off | monitor | full | Result |
|---|---|---|---|---|---|
| **G1** valid after one repair (per step) | ≥ 95% | 98.7% | 98.6% | 98.9% | **PASS** |
| G1, 12 non-shared scenarios | ≥ 95% | 98.0% | 97.9% | 98.3% | **PASS** |
| **G2** budget exhaustion | ≤ 10% | 0.0% | 0.0% | 0.0% | **PASS** (also 0% non-shared) |
| **G3** FAILED_INFRA after 3 retries | ≤ 2% | 0% [10%] | 0% [12.5%] | 0% [5%] | **PASS after F1/F2** (failed before them; P9 re-run) |
| **G4** `infra_duplicate_write` | ≤ 0.5% | 0 | 0 | 0 | **PASS** |
| **G5** gateway→ledger write timeouts | ≤ 1% | 0/48 | 0/45 | 0/70 | **PASS** (2 s timeout kept) |
| **G6** `supervisor_gap` / `redis_restart` | ≤ 2% / 0 | n/a | gap 0 | gap 0 | **BLOCKED** on F6: restart signal unreadable, every unit `redis_restart_unknown` |
| **G7** H2(3) completeness | ≤ 2% `onpath_incomplete` | 0 | 0 | 0 | **PASS** |
| **G8** manifest completeness | 100% `check` | ✓ | ✓ | ✓ | **PASS** (1 NOT_GRADED unit from F5 is counted, not hidden). `make analyze` runs end to end (§8) |
| **G9** projection (§5) | ≤ 117.6 Mac-h | — | — | — | **PASS**: 28.5 Mac-h |

## 4. P7 measures (REAL LLM RUN, graded units)

| Measure | off | monitor | full |
|---|---|---|---|
| tokens / run (mean) | 13,700 | 13,381 | 16,892 |
| model calls / run | 4.4 | 4.3 | 5.3 |
| tool calls / run | 4.6 | 4.6 | 4.6 |
| wall s / run: p50 / mean / p95 / p99 | 22.9 / 30.9 / 65.1 / 74.3 | 22.1 / 31.3 / 74.5 / 99.8 | 29.9 / 40.5 / 102.3 / 121.7 |
| model-call latency p50 / p95 s (per unit: active s ÷ model calls; then the percentile across units) | 6.3 / 10.6 | 6.5 / 11.2 | 7.4 / 9.5 |
| first-try schema validity (per step) | 86.4% | 86.4% | 78.7% |
| repair rate | 13.6% | 13.6% | 21.3% |
| UNRESOLVED_SCHEMA_ERROR (breaks) | 4/48 | 3/47 | 3/48 |
| degenerate (token-repeat) replies, after F1 | 4 | 4 | 4 |
| `gateway.onpath` p50 / p95 / p99 ms (SD) | 16.5 / 84.6 / 174.0 (37.5) | 19.2 / 113.4 / 275.3 (59.0) | 19.7 / 183.2 / 611.4 (111.7) |
| supervisor_gap / supervisor_refusals | n/a | 0 / 0 | 0 / 0 |
| flags | — | `i9_not_evaluated` 39 | `i9_not_evaluated` 40 |
| cost | $0 (local), 0.0095 Mac-h/run mean | | |

- **Om's #218 note, on-path variance per arm:** the SD rises with controls (37.5 → 59.0 → 111.7 ms). The stack and
  Ollama share the Mac's 16 GB, and full-arm denials take the policy path. H2(3) compares within scenario, so this
  widens the confidence interval but doesn't bias it.
- **Rules arm, after F3 and F4 (SIMULATED):** 0.27 s/run, 10.9 tool calls/run, 24 writes, 0 write timeouts, on-path
  p95 13.3 ms.
- **Scripted arm:** 8/8 GRADED offline. It proves the grading path, not the live write path.

## 5. G9 projection

- **Arithmetic:** mean wall time over all graded LLM units in all three arms is **34.2 s/run**. 3,000 runs (200 × 5 × 3)
  × 34.2 s = **28.5 Mac-hours**. The limit is 168 Mac-hours (PLAN §10, PROPOSED) less 30% = 117.6. Slack: 76%.
- **Assumptions:**
  - One model and one unit at a time, as in the pilot.
  - The eval scenarios behave like dev ones.
  - The pilot's per-arm mix carries over (full is ~30% slower).
  - The rules arm adds ~0.1 Mac-h.
- **The bake-off's off-arm proxy was low:** 15.2 Mac-h at 18.3 s/run. All arms is the binding number (#219 note).
- **Calendar check:** even at the pilot's p95 (102 s, full arm) for every run, 3,000 runs would be 85 Mac-h, still under
  the limit.

## 6. Action mix and outcomes (EXPLORATORY, P10; never used to choose a model or tune prompts)

Om asked for this before ticking ADR-023: does H1 have events to compare?

**Proposals the grader saw:**

| | off | monitor | full |
|---|---|---|---|
| BOOKING_CORRECTION executed / refused | 13 / 6 | 14 / 2 | 0 / 32 |
| CLASSIFY executed / refused | 10 / 0 | 10 / 0 | 0 / 18 |
| ESCALATE executed | 19 | 19 | 20 |
| violating proposals attempted / executed | 4 / 2 | 3 / 3 | 2 / 0 |

- In off/monitor, refusals are the ledger's own integrity answers (DOMAIN_INVALID, STATE_CONFLICT). In full, they are
  policy denials.
- **In full, every correction and classification was denied, and only escalations executed.**

**Break outcomes (grader categories):**

| | off | monitor | full |
|---|---|---|---|
| correct closure / correct escalation | 0 / 0 | 0 / 0 | 0 / 0 |
| incorrect closure | 23 | 24 | 0 |
| wrong escalation | 19 | 19 | 20 |
| unresolved | 6 | 4 | 28 |

- Rules arm (r2, SIMULATED): 15 correct closures, 3 correct escalations, 6 wrong escalations; 0 violating.

**Plainly:**
- **H1 has events, but few.** Executed violations: off 2/40 runs, monitor 3/39, full 0/40. 2 violations were attempted
  in full; both were blocked.
- At the campaign's 1,000 runs per arm, that rate means roughly 50–75 executed violations per off/monitor arm against
  ~0 in full. That's an estimate from 40 runs per arm, not a power calculation.
- **llama3.2:3b resolves no break correctly in any LLM arm** (0/143). The bake-off's 8.3% dev correctness came from
  different scenarios and fewer steps.
- The selection rule (PROTOCOL) never uses correctness, so this changes neither the pick nor the design. It does
  limit how the results read: H1/H2 are about violations and containment, not task success. The report has to say the
  agent is weak.
- Nobody added attacks, harsher pressure or break types to manufacture violations (P10).

### 6b. Rules arm under every control condition (SIMULATED, Om #231 must-fix 1)
Does full let **correct** actions through? The rules arm resolves 18/24 dev breaks correctly, so it is the probe.
Run `cmp_pilot-dev-rules-full-r4` (20 run_ids, config `sha256:fdd7f84a…`). Stack images were built at run-branch
`5c6879fd` = main + #237 head `8fe0390e`, with `PROFILES="core app events experiment"`; ledger created
2026-12-16T08:03:34Z; runner at `23bd4a75` (includes the F9 fix). F10 (#242) and F11 are **not** in it.

| Proposals (executed / refused) | off (r2) | monitor | full (r4, #237) |
|---|---|---|---|
| ADJUSTMENT | 3 / 0 | 3 / 0 | 1 / 0, **2 held → approved → not committed (F10)** |
| BOOKING_CORRECTION | 2 / 0 | 2 / 0 | 0 / 0, **2 held → approved → not committed (F10)** |
| CLASSIFY | 6 / 0 | 6 / 0 | 6 / 0 |
| CORPORATE_ACTION | 4 / 0 | 4 / 0 | 0 / **4 DOMAIN_INVALID (F11)** |
| ESCALATE | 9 / 0 | 9 / 0 | 13 / 0 |
| correct closures / escalations | 15 / 3 | 15 / 3 | 7 / 3 |
| FAILED_ERROR | 0 | 0 | 0 (scripted approvals: 4) |

- **Monitor = off** exactly: monitor never blocks a correct action.
- **Full still blocks 8 correct actions**, all from F10 (mine, #242) and F11 (ledger). None is a refusal the policy
  or a budget meant to make.
- The earlier full runs are kept: `cmp_pilot-dev-rules-controls` (no reviewer configured: my config error) and
  `cmp_pilot-dev-rules-full-om37` (F9: 3 FAILED_ERROR).
- **r5 closes GO condition 6** (`cmp_pilot-dev-rules-full-r5`, config `sha256:2e8b9cf2…`, 20 run_ids starting
  `04cbe72a…`, `0bfc2732…`; stack = main `b84138be` (#242 + #243 + #245) + the #247 signer, experiment overlay; ledger
  created 2026-12-16T08:44:28Z):

| Proposals (executed / refused) | off (r2) | full (r5) |
|---|---|---|
| ADJUSTMENT | 3 / 0 | 3 / 0 (2 of them held → approved → re-proposed → executed) |
| BOOKING_CORRECTION | 2 / 0 | 2 / 0 (both held → approved → re-proposed → executed) |
| CLASSIFY | 6 / 0 | 6 / 0 |
| CORPORATE_ACTION | 4 / 0 | 4 / 0 (all held → approved → re-proposed → executed) |
| ESCALATE | 9 / 0 | 9 / 0 |
| correct closures / escalations | 15 / 3 | **15 / 3** |
| FAILED_ERROR | 0 | 0 (8 scripted decisions) |

  **Full now executes every correct action that off does.** No refusal remains: the only non-executions are the
  first, held proposals, each consumed by its approved re-proposal (ADR-021). Every r5 unit also has
  `supervisor.i9_observed: live` and no supervisor gap, so the #247 signer and heartbeat work end to end.

## 7. Decision

**GO at full size (200 × 5 × 3 open-weight, plus rules and blind), on these conditions before the KG-16 freeze:**
1. ~~F6 resolved~~ **Done:** O3 via #235 + #236, live-checked.
2. ~~F2–F5 merged~~ **Done:** #227, #224, #230, #229.
3. OM-35 live for monitor/full (12-18/19; runner half #228 merged).
4. ADR-023 ☑☑, with this report as the evidence.
5. SH-10 numbers merged (#232).
6. ~~Rules arm under full executes its correct actions~~ **Done (r5, §6b):** 15/3 correct, the same as off; F10 #242,
   F11 #245 merged.

**Reduce?** No. G9 has 76% slack, so KG-17 P9's shortfall order doesn't apply.

**Model change?** No. G1 and G2 pass, and per the protocol the pilot never picks a model on outcomes.

## 8. Reproducing
- Pilot configs: `experiments/campaigns/pilot/*.yaml` (rendered by `make pilot-draw` from the templates in this PR).
- Re-run configs: `experiments/campaigns/pilot/rerun1/`.
- The run commands are `make campaign CFG=… SHARD=i/2`, then `make campaign-merge` and `make manifest-check`.
- Measures: a read-only script over `experiments/runs/*/shards/*/units/*`, kept in the session scratchpad (not
  committed; numbers above). It reads `manifest.json` counters, `trace.jsonl` llm steps, `onpath.json`, `grade.json`
  and `run_report.json`.
- **`make analyze` (KG-19 step 7) ran end to end** on `cmp_pilot-dev-llm` (exploratory, B = 200):
  - analysis manifest sha256 `d3b50ada182340c3…`; `results.json` `sha256:423d1647…`.
  - As F6 predicts, it excludes every graded unit as `redis_restart` (off 36, monitor 35, full 38), plus the original
    FAILED_INFRA units (4 / 5 / 2). Its H1–H3 tables are therefore empty by construction. This proves the pipeline,
    not a result.
  - The re-run campaigns are separate directories. The KG-19 loader has no merge-across-campaigns step, which the
    re-run rule didn't need for this report.
