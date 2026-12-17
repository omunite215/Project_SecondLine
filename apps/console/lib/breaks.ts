import "server-only";
// SH-16: the ledger serves breaks per namespace (a missing ns is a typed 422), so "all breaks" means the namespaces of
// the newest runs. Fail closed: any refusal is returned as is, never an empty queue. `more` says the view is cut short
// (more runs, more namespaces than MAX_NS, or a namespace with more than one page), so the UI never reads as complete.
import { api, type Result } from "./ledger";
import type { BreakItem } from "./types";
import { summarize, type OverviewCounts } from "./overview";

export const MAX_NS = 12;
export type Breaks = { items: BreakItem[]; namespaces: string[]; more: boolean };

export async function recentNamespaces(token: string): Promise<Result<{ namespaces: string[]; more: boolean }>> {
  const runs = await api.runs(token, {});
  if (!runs.ok) return runs;
  const all = [...new Set(runs.value.items.map((x) => x.ns))];
  return { ok: true, value: { namespaces: all.slice(0, MAX_NS), more: all.length > MAX_NS || !!runs.value.next_cursor } };
}

export async function breaksIn(token: string, namespaces: string[], moreAlready = false): Promise<Result<Breaks>> {
  const pages = await Promise.all(namespaces.map((n) => api.breaks(token, { ns: n })));
  const refused = pages.find((x) => !x.ok);
  if (refused && !refused.ok) return refused;
  const ok = pages.flatMap((x) => (x.ok ? [x.value] : []));
  return { ok: true, value: { items: ok.flatMap((p) => p.items), namespaces, more: moreAlready || ok.some((p) => !!p.next_cursor) } };
}

/** SH-16: the overview counts for this session (page render and the polled /api/overview). */
export async function loadOverview(token: string): Promise<OverviewCounts> {
  const [held, runs] = await Promise.all([api.approvals(token, { status: "PENDING" }), api.runs(token, {})]);
  const recent = await recentNamespaces(token);
  const breaks = recent.ok ? await breaksIn(token, recent.value.namespaces, recent.value.more) : recent;
  return summarize(held, runs, breaks);
}
