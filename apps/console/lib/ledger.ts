import "server-only";
// OM-21: the console's only way to the review API (OM-20, ADR-022): bearer from the session cookie, fail-closed call
// from lib/http.ts.
import { makeCall, q, type Result } from "./http";
import type { ApprovalDetail, BreakItem, DecisionLogEntry, DecisionReceipt, LoginResponse, Page, RunSummary } from "./types";

export type { Result } from "./http";
export const BASE = process.env.SL_REVIEW_API_URL ?? "http://127.0.0.1:8081";
export const call = makeCall(BASE);

export const api = {
  login: (user_id: string, login_secret: string) => call<LoginResponse>("POST", "/review/v1/login", null, { user_id, login_secret }),
  approvals: (t: string, p: { status?: string; cursor?: string }) =>
    call<Page<ApprovalDetail>>("GET", `/review/v1/approvals${q({ ...p, limit: "50" })}`, t),
  approval: (t: string, id: string) => call<ApprovalDetail>("GET", `/review/v1/approvals/${encodeURIComponent(id)}`, t),
  decide: (t: string, id: string, body: unknown) => call<ApprovalDetail>("POST", `/review/v1/approvals/${encodeURIComponent(id)}/decision`, t, body),
  runs: (t: string, p: { cursor?: string; ns?: string }) => call<Page<RunSummary>>("GET", `/review/v1/runs${q({ ...p, limit: "50" })}`, t),
  run: (t: string, id: string) => call<RunSummary>("GET", `/review/v1/runs/${encodeURIComponent(id)}`, t),
  receipts: (t: string, id: string, cursor?: string) =>
    call<Page<DecisionReceipt>>("GET", `/review/v1/runs/${encodeURIComponent(id)}/receipts${q({ cursor, limit: "100" })}`, t),
  decisions: (t: string, id: string, cursor?: string) =>
    call<Page<DecisionLogEntry>>("GET", `/review/v1/runs/${encodeURIComponent(id)}/decisions${q({ cursor, limit: "100" })}`, t),
  breaks: (t: string, p: { ns?: string; cursor?: string }) => call<Page<BreakItem>>("GET", `/review/v1/breaks${q({ ...p, limit: "100" })}`, t),
};

/** Every page of a run's receipts or decisions (a run is bounded by its budget, so this terminates). */
export async function all<T>(fetchPage: (cursor?: string) => Promise<Result<Page<T>>>, max = 20): Promise<Result<T[]>> {
  const out: T[] = [];
  let cursor: string | undefined;
  for (let i = 0; i < max; i++) {
    const r = await fetchPage(cursor);
    if (!r.ok) return r;
    out.push(...r.value.items);
    if (!r.value.next_cursor) return { ok: true, value: out };
    cursor = r.value.next_cursor;
  }
  return { ok: true, value: out };
}
