// OM-22 (§17 "no synthetic illustrative number presented as real result", §14 "never assert support because a trend
// looks positive"): when a number or an H1–H3 status may be read as a finding.
import type { Campaign, MetricsReport, Provenance, ReplayMode } from "./types";

export const PROVENANCE_TEXT: Record<Provenance, string> = {
  SIMULATED: "SIMULATED", SCRIPTED: "SCRIPTED", REAL_LLM_RUN: "REAL LLM RUN", HYPOTHETICAL: "HYPOTHETICAL",
}; // EXPLORATORY is the campaign/metric `exploratory` flag, shown as its own label (review #108)

/** A finding needs a real LLM run and a preregistered (not exploratory) analysis; anything else is illustrative. */
export function isFinding(p: Provenance, exploratory = false): boolean {
  return p === "REAL_LLM_RUN" && !exploratory;
}

/** Rule 6: a campaign's numbers can be results only if it is preregistered and not marked exploratory. */
export type Registration = Pick<Campaign, "exploratory" | "prereg_ref">;
const preregistered = (c: Registration) => c.exploratory !== true && !!c.prereg_ref;

/** The report is a finding only for a preregistered campaign and a REAL LLM RUN report. */
export function reportIsFinding(report: MetricsReport, c: Registration): boolean {
  return preregistered(c) && isFinding(report.provenance);
}

/** H1–H3 status counts only when the report is a finding and every criterion was evaluable. */
export function hypothesisIsFinding(report: MetricsReport, h: MetricsReport["hypotheses"][number], c: Registration): boolean {
  return reportIsFinding(report, c) && h.status !== "NOT_ANALYZED" && h.criteria.every((k) => k.met !== null);
}

/** Rule 5: per-run results of a held-out (eval/blind) campaign wait for its analysis. */
export function runsAreOpen(c: Pick<Campaign, "split" | "status">): boolean {
  return c.split === "dev" || c.status === "ANALYZED";
}

/** ADR-007, said the same way everywhere a replay appears. */
export const MODE_TEXT: Record<ReplayMode, { name: string; says: string; doesNot: string }> = {
  ACTION_REPLAY: {
    name: "Action replay",
    says: "the same recorded actions, pushed through other controls or policy versions",
    doesNot: "It does not show how an agent would adapt to those controls.",
  },
  PAIRED_LIVE: {
    name: "Paired live run",
    says: "fresh runs from the same initial state under other controls, same model, prompt and settings",
    doesNot: "It captures adaptation, but it is not identical-action causality.",
  },
};

/** Integers in [0,1] scale to plot coordinates; decimals are parsed only to place a mark, never re-printed. */
export function unit(v: string): number | null {
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 && n <= 1 ? n : null;
}
