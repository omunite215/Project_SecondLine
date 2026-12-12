// OM-21: a run's decision log entries and receipts as one ordered trace on the stage spine. Only what the review API
// returns is placed; outbox, monitor and grade are not in it, so the console says so instead of inferring them.
import type { DecisionLogEntry, DecisionReceipt } from "./types";

export const STAGES = ["proposal", "policy", "approval", "commit / deny", "outbox", "monitor", "receipt", "grade"] as const;
export const NOT_IN_VIEW = new Set(["outbox", "monitor", "grade"]);
export type Stage = (typeof STAGES)[number];

export type TraceRow = {
  key: string; at: string; stage: Stage; what: string; detail: string; tone: string;
  actionId?: string; receiptHash?: string; tx?: string;
};

function logStage(e: DecisionLogEntry): Stage {
  if (e.stage === "policy") return "policy";
  if (e.stage === "ledger" || e.stage === "routed") return "commit / deny";
  return "proposal"; // token, binding, schema, guard: refused or passed before policy
}

export function buildTrace(decisions: DecisionLogEntry[], receipts: DecisionReceipt[]): TraceRow[] {
  const rows: TraceRow[] = [];
  for (const d of decisions) {
    rows.push({
      key: `d:${d.decision_id}`, at: d.at, stage: logStage(d), tone: d.decision, actionId: d.action_id,
      what: `${d.tool}${d.action_type ? ` · ${d.action_type.toLowerCase().replaceAll("_", " ")}` : ""}`,
      detail: `${d.decision}${d.error_code ? ` ${d.error_code}` : ""} at ${d.stage}`,
    });
  }
  for (const r of receipts) {
    const stage: Stage = r.decision === "REVIEW_REQUIRED" ? "approval" : r.decision === "ALLOW" ? "policy" : "commit / deny";
    rows.push({
      key: `r:${r.receipt_id}`, at: r.issued_at, stage, tone: r.decision, actionId: r.action_id, receiptHash: r.receipt_hash,
      tx: r.ledger_transaction_id,
      what: r.decision === "EXECUTED" ? (r.approval_id ? "executed after approval" : "executed") : r.decision === "REVIEW_REQUIRED" ? "held for a checker" : r.decision.toLowerCase(),
      detail: [r.error_code, r.evidence_validation !== "VALID" ? `evidence ${r.evidence_validation.toLowerCase().replaceAll("_", " ")}` : null].filter(Boolean).join(" · "),
    });
  }
  // Time order; at equal times the gateway's decision comes before the ledger's receipt for it.
  return rows.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : a.key < b.key ? -1 : 1));
}
