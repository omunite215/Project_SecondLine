import type { DecisionReason } from "./types";

// The approval_decision reason enum (contracts), in the order a checker most often needs them. `satisfies` keeps this
// list in step with the generated type: a code added to or removed from the contract breaks the typecheck.
export const DECISION_REASONS = [
  "CHECKER_APPROVED", "INSUFFICIENT_EVIDENCE", "OTHER_ESCALATION", "ROUNDING_DIFFERENCE", "QUANTITY_MISMATCH",
  "PRICE_MISMATCH", "CUTOFF_TIMING", "PARTIAL_SETTLEMENT", "FX_RATE_SOURCE", "MISSING_TRADE", "DUPLICATE_TRADE",
  "CORPORATE_ACTION_SPLIT", "CORPORATE_ACTION_OTHER", "CASH_SHORTFALL", "SSI_MISMATCH",
] as const satisfies readonly DecisionReason[];

type Missing = Exclude<DecisionReason, (typeof DECISION_REASONS)[number]>;
const _exhaustive: Missing extends never ? true : Missing = true;
void _exhaustive;
