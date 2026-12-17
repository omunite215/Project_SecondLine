// SH-16: the overview counts, shared by the server render (app/page.tsx) and the polled /api/overview route. A refused
// source is null (shown as n/a), never zero; `more` marks a count cut short by paging.
import type { Result } from "./http";
import type { ApprovalDetail, Page, RunSummary } from "./types";
import type { Breaks } from "./breaks";

export type Count = { n: number | null; more: boolean };
export type OverviewCounts = { held: Count; runs: Count; halted: Count; openBreaks: Count };

const NA: Count = { n: null, more: false };

export function summarize(held: Result<Page<ApprovalDetail>>, runs: Result<Page<RunSummary>>, breaks: Result<Breaks>): OverviewCounts {
  return {
    held: held.ok ? { n: held.value.items.length, more: !!held.value.next_cursor } : NA,
    runs: runs.ok ? { n: runs.value.items.length, more: !!runs.value.next_cursor } : NA,
    halted: runs.ok ? { n: runs.value.items.filter((r) => r.status === "HALTED").length, more: false } : NA,
    openBreaks: breaks.ok ? { n: breaks.value.items.filter((b) => b.status !== "RESOLVED").length, more: breaks.value.more } : NA,
  };
}
