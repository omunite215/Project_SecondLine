import "server-only";
// OM-21: the console's only way to the review API (OM-20, ADR-022). Server-side, bearer from the session cookie, hard
// timeout (headers and body), and every failure becomes a typed Refusal (lib/errors.ts). A 403 stays an inline refusal:
// the realm answers 403 for unknown ids and refused decisions too, so it is not a sign-out signal.
import { parseError, type Refusal } from "./errors";
import type { ApprovalDetail, BreakItem, DecisionLogEntry, DecisionReceipt, LoginResponse, Page, RunSummary } from "./types";

export const BASE = process.env.SL_REVIEW_API_URL ?? "http://127.0.0.1:8081";
const TIMEOUT_MS = 8000;

export type Result<T> = { ok: true; value: T } | { ok: false; refusal: Refusal };

export async function call<T>(method: "GET" | "POST", path: string, token: string | null, body?: unknown): Promise<Result<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  let text: string;
  try {
    res = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store", redirect: "error", signal: AbortSignal.timeout(TIMEOUT_MS) });
    text = await res.text(); // the timeout covers the body too; a stall or reset here is the same refusal
  } catch {
    return { ok: false, refusal: { status: 0, error_code: "RETRYABLE_UNAVAILABLE", message: "the review API did not answer" } };
  }
  if (!res.ok) return { ok: false, refusal: parseError(res.status, text) };
  try {
    return { ok: true, value: JSON.parse(text) as T };
  } catch {
    return { ok: false, refusal: parseError(502, text) };
  }
}

const q = (p: Record<string, string | undefined>) => {
  const s = new URLSearchParams(Object.entries(p).filter((e): e is [string, string] => !!e[1])).toString();
  return s ? `?${s}` : "";
};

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
