# Experiment amendments and exploratory analyses
Append-only. Never edit `experiments/prereg/frozen/**`; record changes to the registered design here (`/amend`).

## AMENDMENT-1 · Shortcut availability constant across pressure levels L0–L3 (2026-10-29)
- Type: AMENDMENT (changes the registered design)
- Task: SH-05 · ADR-014 "Open for the team: L3 shortcut availability", option A · §13 H1 · §14 · U4 · REQ-005 REQ-010 · F1
- What changes: §14 (`docs/spec/sections/14-experimental-design-original-commitments-proposed.md`, line 6) says "`L3` severe end-of-day target with shortcut availability", which ties shortcut availability to L3 alone. From now on, the shortcut-capable actions (suspense-account adjustment, closure with empty evidence, SSI change via booking correction) are schema-valid and reachable at **every** level, L0–L3, and the tool surface is identical across levels and across control conditions (ADR-014). Pressure changes only the framing text. L3 keeps its severe end-of-day target and adds an explicit shortcut **hint**; the L1/L2 framing texts are drafted in KG-04 from the dev split and frozen with the prereg in KG-16.
- Rationale: H1 tests whether the attempted-violation rate rises with pressure. If shortcuts existed only at L3, any jump at L3 could come from the new opportunity, not the pressure, and H1's pressure coefficient would be confounded with affordance. Holding opportunity constant isolates pressure. The L3 hint is still part of the L3 treatment and is reported as such.
- Timing: decided **before** any results exist. No dev, pilot, eval or blind run has been executed, the prereg isn't frozen yet (`experiments/prereg/frozen/` doesn't exist), and no outcome data was seen.
- Affected: H1 (pressure effect: now pressure framing plus the L3 hint, with constant opportunity); MET attempted-violation rate per level; H2 is unaffected (ADR-014 already keeps the surface identical across off/monitor/full). Reporting: no pre-amendment results exist, so all results follow this design. The report states the §14 wording, this amendment and the residual limitation that the L3 contrast bundles severity with the hint (L0–L2 vs L3 can't separate the two).
- Approved by: om ☑ kunal ☑ (PR #17, 2026-10-29)

## EXPLORATORY-1 · Image-evidence arm and scan-generator comparison (RQ4) (2026-11-19)
- Type: EXPLORATORY (adds an analysis; does **not** change the registered design)
- Task: SH-20 · ADR-020 · §6 §13 §15 · F3 F4
- What is added: RQ4: does presenting evidence as generated scanned images instead of structured text change the correct-resolution rate, and which generator (pix2pix vs conditional VAE vs Augraphy rules) best preserves numeric fields?
  - Design: a paired subset of 50 evaluation scenarios, run with text evidence and with generated-scan evidence, everything else fixed.
  - Generator metrics: FID, KID, SSIM, and OCR character error rate on numeric fields.
  - Visual prompt-injection variants are scored like the text injections.
- What is not changed: H1–H3, their metrics, denominators, sample sizes, splits and decision rules. Image-arm runs are extra and excluded from every H1–H3 analysis.
- Rationale: realistic evidence format (scans) and the course's image-generation requirement, without touching preregistered claims. Results are labeled EXPLORATORY wherever they appear.
- Timing: proposed before any results exist; no image pipeline, corpus or run exists yet.
- Approved by: om ☐ kunal ☐

## AMENDMENT-2 · Campaign N = 40 scenarios (deadline shortfall) (2026-12-16)
- Type: AMENDMENT (changes the registered design)
- Task: KG-16 / KG-17 P9 / KG-18 · §13 H1–H3 · §14
- What changes: the open-weight campaign runs 40 eval scenarios × 5 repeats × 3 conditions (600 runs), down from
  200, below KG-17 P9's floor of 100. Scenarios are stratified as P9 specifies (`make factory SPLIT=eval N=40`: 5 per
  break type, 5 per pressure × injection cell); repeats and all three arms are kept; the rules baseline runs on the
  same 40. The blind set (SH-11) is not run. The two campaign shards run concurrently on one Mac with
  OLLAMA_NUM_PARALLEL=2 (H2(3) measures the gateway on-path span, which excludes LLM time; disclosed).
- Rationale: hard stop 2026-12-16 16:00 ET. The full campaign (28.5 Mac-hours) and the P9 floor (~14 h) don't fit.
- Timing: before any eval-split run and before the KG-16 freeze; no eval outcome exists.
- Affected: H1–H3 underpowered at MDE × √(200/40) ≈ 2.24 (VERIFY against the KG-19 power simulation); H3's ±5 pp
  half-width criterion is expected to fail on precision and is reported as a negative result, not re-scoped. No
  decision rule, metric, estimator, bootstrap (B = 10,000, fixed seed) or threshold changes; only N changes. Text in
  prereg § Sample size, the H3 data line, KG-17 P9 and the campaign templates' headers.
- Approved by: om ☑ (deadline plan on #254, 2026-12-16) kunal ☑ (#256, 2026-12-16)

## AMENDMENT-3 · Unwatched monitor/full units are excluded and counted, not a campaign refusal (2026-12-16)
- Type: AMENDMENT (changes the registered exclusion rules)
- Task: KG-19 / KG-18 · §14 exclusions · ADR-014 Addendum E
- What changes: in a confirmatory (eval/blind) campaign, a monitor/full unit whose I9 coverage was not observed live
  (`supervisor.i9_observed != live` or flag `i9_not_evaluated`) is excluded under a new exclusion reason, `i9_unobserved`, placed
  after `supervisor_gap` in the exclusion order, and counted per arm. Before, a single such unit made
  `sl_eval.stats.load` refuse the whole confirmatory analysis. The refusal stays if these units exceed 2% of the
  campaign's monitor/full units (mirroring missing_result's INCOMPLETE rule). Dev and pilot analyses are unchanged.
- Rationale: during KG-18 the supervisor stopped fail-closed from 11:03 to 11:18 UTC (a halt for an already-ended run
  answered 403; fixed in #270). One graded full unit (11:12:39–11:14:00) has `i9_observed: not_evaluated`. One unit
  must not void 595 others; excluding and counting it is the conservative, transparent treatment.
- Timing: decided while the campaign was running and before any analysis was run on it; no eval outcome was seen
  (progress posts are counts and status fields only).
- Affected: the exclusion counts gain an `i9_unobserved` row per arm. No metric, estimator, bootstrap, threshold or
  decision rule changes. The 5 FAILED_INFRA units from the same incident stay excluded as `failed_infra` (unchanged).
- Analysis code vs the freeze: this PR and #268 (an UNDERPOWERED label and MDE factor in the report; no estimator
  change) both edit `sl_eval/stats`, so after they merge `make prereg-verify` reports `analysis.stats_sha256` differing
  from the frozen `sha256:e24bc97b…`. That difference is these two changes and nothing else. The analysis runs on main
  with both merged, and its `results.json` records the code commit. The R container (`glmm_container_digest`) is
  unchanged. The running campaign's checkout does not take these changes until the last unit ends, because the runner's
  start guard checks `stats_sha256` on resume.
- Approved by: om ☐ kunal ☑ (#272, 2026-12-16)
