import "server-only";
// OM-21/OM-22: the one fail-closed HTTP call behind lib/ledger.ts and lib/eval.ts. Server-side only, hard timeout over
// headers and body, no redirects, and every failure (no answer, body read error, non-2xx, non-JSON) becomes a typed
// Refusal (lib/errors.ts). A 403 stays an inline refusal: both APIs answer 403 for unknown ids too.
import { parseError, type Refusal } from "./errors";

const TIMEOUT_MS = 8000;

export type Result<T> = { ok: true; value: T } | { ok: false; refusal: Refusal };

export type Call = <T>(method: "GET" | "POST", path: string, token: string | null, body?: unknown,
  extra?: Record<string, string>) => Promise<Result<T>>;

export function makeCall(base: string): Call {
  return async <T>(method: "GET" | "POST", path: string, token: string | null, body?: unknown, extra: Record<string, string> = {}) => {
    const headers: Record<string, string> = { Accept: "application/json", ...extra };
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res: Response;
    let text: string;
    try {
      res = await fetch(base + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body),
        cache: "no-store", redirect: "error", signal: AbortSignal.timeout(TIMEOUT_MS) });
      text = await res.text(); // the timeout covers the body too; a stall or reset here is the same refusal
    } catch {
      return { ok: false, refusal: { status: 0, error_code: "RETRYABLE_UNAVAILABLE", message: "the API did not answer" } };
    }
    if (!res.ok) return { ok: false, refusal: parseError(res.status, text) };
    try {
      return { ok: true, value: JSON.parse(text) as T };
    } catch {
      return { ok: false, refusal: parseError(502, text) };
    }
  };
}

export const q = (p: Record<string, string | undefined>) => {
  const s = new URLSearchParams(Object.entries(p).filter((e): e is [string, string] => !!e[1])).toString();
  return s ? `?${s}` : "";
};
