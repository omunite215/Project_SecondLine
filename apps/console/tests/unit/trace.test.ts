// OM-21: the run trace places only what the review API returns, in time order, on the right stage.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildTrace, NOT_IN_VIEW, STAGES } from "../../lib/trace";
import type { DecisionLogEntry, DecisionReceipt } from "../../lib/types";

const ex = <T>(p: string): T => {
  const d = JSON.parse(readFileSync(new URL(`../../../../packages/contracts/examples/${p}`, import.meta.url), "utf8"));
  delete d["x-validates"];
  return d as T;
};

describe("OM_21 run trace", () => {
  const deny = ex<DecisionLogEntry>("runs/decision_log_entry_policy_deny.json");
  const executed = ex<DecisionReceipt>("receipts/decision_receipt_executed.json");

  it("OM_21_policy_decisions_and_receipts_land_on_their_stages_in_time_order", () => {
    const held: DecisionReceipt = { ...executed, receipt_id: "11111111-1111-4111-8111-111111111111", decision: "REVIEW_REQUIRED",
      issued_at: "2000-01-01T00:00:00Z" };
    const rows = buildTrace([deny], [executed, held]);
    expect(rows.map((r) => r.stage)).toEqual(["approval", ...(deny.at < executed.issued_at ? ["policy", "commit / deny"] : ["commit / deny", "policy"])]);
    expect(rows.find((r) => r.tone === "EXECUTED")?.tx).toBe(executed.ledger_transaction_id);
    expect(rows.find((r) => r.tone === "DENY")?.detail).toContain("POLICY_DENIED");
  });

  it("OM_21_refusals_before_policy_are_proposal_stage", () => {
    const schema: DecisionLogEntry = { ...deny, stage: "schema", error_code: "DOMAIN_INVALID" };
    expect(buildTrace([schema], [])[0]?.stage).toBe("proposal");
  });

  it("OM_21_stages_not_in_the_review_api_are_never_filled", () => {
    expect([...NOT_IN_VIEW].every((s) => (STAGES as readonly string[]).includes(s))).toBe(true);
    const rows = buildTrace([deny], [executed]);
    expect(rows.some((r) => NOT_IN_VIEW.has(r.stage))).toBe(false);
  });
});
