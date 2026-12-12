"use server";
// OM-21 T-UI-01: the console checks the reason code before it calls the ledger (a hint for the reviewer), and the ledger
// enforces every rule again (checker role, checker_id == token sub, maker != checker, digest, single use, expiry).
import { revalidatePath } from "next/cache";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import type { Refusal } from "@/lib/errors";
import type { ApprovalDetail, DecisionReason } from "@/lib/types";
import { DECISION_REASONS } from "@/lib/reasons";

export type DecideState = { refusal?: Refusal; error?: string; done?: ApprovalDetail } | undefined;

export async function decide(_prev: DecideState, form: FormData): Promise<DecideState> {
  const s = await requireSession();
  const approvalId = String(form.get("approval_id") ?? "");
  const digest = String(form.get("action_digest") ?? "");
  const decision = String(form.get("decision") ?? "");
  const reason = String(form.get("reason_code") ?? "");
  if (decision !== "APPROVE" && decision !== "REJECT") return { error: "Choose Approve or Reject." };
  if (!DECISION_REASONS.includes(reason as DecisionReason)) return { error: "A reason code is required for every decision." };
  const r = await api.decide(s.token, approvalId, {
    approval_id: approvalId, action_digest: digest, checker_id: s.userId, decision, reason_code: reason,
    decided_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
  });
  revalidatePath(`/approvals/${approvalId}`);
  revalidatePath("/approvals");
  return r.ok ? { done: r.value } : { refusal: r.refusal };
}
