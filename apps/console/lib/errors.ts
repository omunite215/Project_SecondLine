// OM-21 NFR-12: the ledger's typed refusal, shown verbatim (code + its message) with a plain sentence for the reviewer.
// The console never turns a refusal into an outcome: anything that is not a contract error body is RETRYABLE_UNAVAILABLE.
import type { ErrorCode, ErrorResponse } from "./types";

const SENTENCE: Record<ErrorCode, string> = {
  PERMISSION_DENIED: "The ledger refused this for your identity or role. Only a checker decides, as themselves, and never on a hold they made.",
  POLICY_DENIED: "Policy denied the action.",
  REVIEW_REQUIRED: "The action is held for a checker.",
  APPROVAL_EXPIRED: "This hold expired before a decision. The agent must propose again.",
  EVIDENCE_STALE: "The cited evidence changed since the hold was made. Nothing was decided.",
  STATE_CONFLICT: "This hold was decided already, or the action changed (digest mismatch). Reload to see its state.",
  IDEMPOTENCY_CONFLICT: "The same request key was used with a different body.",
  DOMAIN_INVALID: "The request was malformed or failed a domain check. Nothing was changed.",
  INSUFFICIENT_EVIDENCE: "The cited evidence does not support the claimed reason.",
  RUN_HALTED: "The run is halted. No further actions are accepted for it.",
  RETRYABLE_UNAVAILABLE: "The ledger is unavailable or did not answer with a contract error. Nothing is assumed; try again.",
};

export function explain(code: ErrorCode): string {
  return SENTENCE[code];
}

export function isErrorCode(c: unknown): c is ErrorCode {
  return typeof c === "string" && Object.hasOwn(SENTENCE, c);
}

export type Refusal = Pick<ErrorResponse, "error_code" | "message"> & { status: number; request_id?: string };

export function parseError(status: number, body: string): Refusal {
  try {
    const b = JSON.parse(body) as Partial<ErrorResponse>;
    if (isErrorCode(b.error_code) && typeof b.message === "string") {
      return { status, error_code: b.error_code, message: b.message, request_id: b.request_id };
    }
  } catch {
    /* not JSON: fall through */
  }
  return { status, error_code: "RETRYABLE_UNAVAILABLE", message: `the ledger answered HTTP ${status} without a contract error body` };
}
