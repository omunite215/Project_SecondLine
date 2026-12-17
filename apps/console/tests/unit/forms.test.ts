// SH-16: client-side form checks (TanStack Form validators). They are hints only: every server action re-checks with
// the same functions, and the ledger / eval API enforce the rules again.
import { describe, expect, it } from "vitest";
import { policyHashError, reasonError, replicationsError, reviewerIdError, secretError } from "../../lib/forms";

describe("SH_16 form validators", () => {
  it("SH_16_reviewer_id_shape", () => {
    expect(reviewerIdError("usr_00001001")).toBeUndefined();
    expect(reviewerIdError("")).toMatch(/Enter your reviewer id/);
    expect(reviewerIdError("Robert'); drop")).toMatch(/usr_00001001/);
  });
  it("SH_16_secret_required_and_never_echoed", () => {
    expect(secretError("")).toMatch(/Enter the dev login secret/);
    expect(secretError("abc-secret")).toBeUndefined();
    expect(secretError("")).not.toContain("abc");
  });
  it("SH_16_reason_code_must_be_from_the_contract", () => {
    expect(reasonError("")).toBe("A reason code is required for every decision.");
    expect(reasonError("MADE_UP")).toBe("A reason code is required for every decision.");
    expect(reasonError("CHECKER_APPROVED")).toBeUndefined();
  });
  it("SH_16_replications_whole_1_to_10", () => {
    expect(replicationsError("3")).toBeUndefined();
    for (const v of ["0", "11", "2.5", "", "x"]) expect(replicationsError(v)).toBe("Replications: a whole number from 1 to 10.");
  });
  it("SH_16_policy_hash_optional_but_exact", () => {
    expect(policyHashError("")).toBeUndefined();
    expect(policyHashError(`sha256:${"a".repeat(64)}`)).toBeUndefined();
    expect(policyHashError("sha256:abc")).toBe("A policy bundle hash is sha256:<64 hex>.");
  });
});
