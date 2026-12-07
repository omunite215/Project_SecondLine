// OM-21: names for the generated contract types (lib/api/*.d.ts come from `pnpm gen`; never edit them by hand).
import type { components as R } from "./api/review";
import type { components as I } from "./api/items";

type S = I["schemas"];
export type ApprovalDetail = S["approval_detail"];
export type RunSummary = S["run_summary"];
export type BreakItem = S["break_item"];
export type DecisionReceipt = S["decision_receipt"];
export type DecisionLogEntry = S["decision_log_entry"];
export type ErrorResponse = S["error_response"];
export type ErrorCode = ErrorResponse["error_code"];
export type HeldAction = NonNullable<ApprovalDetail["held_action"]>;
export type LoginResponse = R["schemas"]["login_response.schema"];
export type Role = LoginResponse["role"];
export type ApprovalDecision = R["schemas"]["approval_decision.schema"];
export type DecisionReason = ApprovalDecision["reason_code"];
export type ApprovalStatus = ApprovalDetail["status"];
export type Page<T> = { items: T[]; next_cursor: string | null };
