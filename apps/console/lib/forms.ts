// SH-16: form checks shared by the TanStack Form validators (client hints) and the server actions (which re-check).
// The ledger and the eval API enforce every rule again; nothing here is a security boundary.
import { DECISION_REASONS } from "./reasons";
import type { DecisionReason } from "./types";

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const POLICY_HASH = /^sha256:[0-9a-f]{64}$/;
export const REVIEWER_ID = /^[a-z]{2,6}_[0-9A-Za-z]{8,32}$/;

export const reviewerIdError = (v: string) =>
  !v.trim() ? "Enter your reviewer id." : REVIEWER_ID.test(v.trim()) ? undefined : "A reviewer id looks like usr_00001001.";
export const secretError = (v: string) => (v ? undefined : "Enter the dev login secret.");
export const reasonError = (v: string) =>
  DECISION_REASONS.includes(v as DecisionReason) ? undefined : "A reason code is required for every decision.";
export const replicationsError = (v: string) => {
  const n = Number(v);
  return v.trim() !== "" && Number.isInteger(n) && n >= 1 && n <= 10 ? undefined : "Replications: a whole number from 1 to 10.";
};
export const policyHashError = (v: string) => (!v.trim() || POLICY_HASH.test(v.trim()) ? undefined : "A policy bundle hash is sha256:<64 hex>.");
