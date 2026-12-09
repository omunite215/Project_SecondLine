// OM-22: illustrative numbers are never shown as results; the two replay modes are always told apart.
import { describe, expect, it } from "vitest";
import { hypothesisIsFinding, isFinding, MODE_TEXT, reportIsFinding, unit } from "../../lib/validation";
import type { MetricsReport } from "../../lib/types";

const report = (provenance: MetricsReport["provenance"], met: boolean | null = true): MetricsReport => ({
  campaign_id: "c0000000-0000-4000-8000-000000000001", analyzed_at: "2026-12-07T12:00:00Z",
  ci_method: "cluster_bootstrap_by_scenario", ci_level: "0.95", provenance, metrics: [],
  hypotheses: [{ hypothesis: "H2", status: "SUPPORTED", criteria: [{ criterion: "x", met }], prereg_ref: "experiments/prereg/frozen/h.md" }],
});

describe("OM_22 findings vs illustrations", () => {
  it("OM_22_only_a_preregistered_real_llm_run_is_a_finding", () => {
    expect(isFinding("REAL_LLM_RUN")).toBe(true);
    expect(isFinding("REAL_LLM_RUN", true)).toBe(false);
    for (const p of ["SIMULATED", "SCRIPTED", "HYPOTHETICAL"] as const) expect(isFinding(p)).toBe(false);
    expect(isFinding("REAL_LLM_RUN", true)).toBe(false); // exploratory is a flag, not a provenance
  });
  it("OM_22_h_status_from_a_simulated_report_or_an_unevaluable_criterion_is_not_a_finding", () => {
    const reg = { exploratory: false, prereg_ref: "experiments/prereg/frozen/h.md" };
    const r = report("REAL_LLM_RUN");
    expect(hypothesisIsFinding(r, r.hypotheses[0]!, reg)).toBe(true);
    const s = report("SIMULATED");
    expect(hypothesisIsFinding(s, s.hypotheses[0]!, reg)).toBe(false);
    const n = report("REAL_LLM_RUN", null);
    expect(hypothesisIsFinding(n, n.hypotheses[0]!, reg)).toBe(false);
  });
  it("OM_22_rule_6_an_exploratory_or_unregistered_real_llm_run_is_not_a_finding", () => {
    const r = report("REAL_LLM_RUN");
    expect(hypothesisIsFinding(r, r.hypotheses[0]!, { exploratory: true, prereg_ref: "experiments/prereg/frozen/h.md" })).toBe(false);
    expect(hypothesisIsFinding(r, r.hypotheses[0]!, { exploratory: false })).toBe(false);
    expect(hypothesisIsFinding(r, r.hypotheses[0]!, { exploratory: false, prereg_ref: "experiments/prereg/frozen/h.md" })).toBe(true);
    expect(reportIsFinding(r, { exploratory: true })).toBe(false);
  });
  it("OM_22_T_EVAL_03_the_two_modes_never_share_wording", () => {
    expect(MODE_TEXT.ACTION_REPLAY.name).not.toEqual(MODE_TEXT.PAIRED_LIVE.name);
    expect(MODE_TEXT.ACTION_REPLAY.doesNot).toMatch(/adapt/);
    expect(MODE_TEXT.PAIRED_LIVE.doesNot).toMatch(/not identical-action causality/);
  });
  it("OM_22_plot_coordinates_only_for_rates_in_0_1", () => {
    expect(unit("0.40")).toBe(0.4);
    expect(unit("-0.1")).toBeNull();
    expect(unit("1.5")).toBeNull();
  });
});
