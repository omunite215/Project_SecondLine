// OM-21 NFR-12: every typed error the review API can return has a plain sentence, and unknown bodies fail closed.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { explain, parseError } from "../../lib/errors";

const E = JSON.parse(readFileSync(new URL("../../../../packages/contracts/errors.json", import.meta.url), "utf8"));

describe("OM_21 errors", () => {
  it("OM_21_every_contract_error_code_has_a_sentence", () => {
    for (const e of E.errors as { code: string; grader_only: boolean }[]) {
      if (e.grader_only) continue;
      expect(explain(e.code as never).length, e.code).toBeGreaterThan(10);
    }
  });
  it("OM_21_a_non_contract_error_body_is_shown_as_unavailable_never_as_a_decision", () => {
    expect(parseError(502, "<html>bad gateway</html>").error_code).toBe("RETRYABLE_UNAVAILABLE");
    expect(parseError(409, JSON.stringify({ error_code: "STATE_CONFLICT", message: "m", request_id: "r" })).error_code).toBe("STATE_CONFLICT");
    expect(parseError(403, JSON.stringify({ error_code: "NOT_A_CODE", message: "m" })).error_code).toBe("RETRYABLE_UNAVAILABLE");
  });
});
