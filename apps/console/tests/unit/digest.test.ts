// OM-21 T-UI-01: the console recomputes a held action's digest exactly as the ledger does (ADR-011 vectors, OM-02).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { actionDigest, canonicalize, digestInput } from "../../lib/jcs";

const V = JSON.parse(readFileSync(new URL("../../../../packages/contracts/test-vectors/action_digest.json", import.meta.url), "utf8"));

describe("OM_21 action digest", () => {
  for (const c of V.cases as { name: string; action: Record<string, unknown>; canonical: string; action_digest: string }[]) {
    it(`OM_21_digest_matches_vector_${c.name}`, async () => {
      expect(canonicalize(digestInput(c.action))).toBe(c.canonical);
      expect(await actionDigest(c.action)).toBe(c.action_digest);
    });
  }
  it("OM_21_explanation_and_per_request_ids_never_change_the_digest", async () => {
    const a = V.cases[0].action;
    expect(await actionDigest({ ...a, agent_explanation: "trust me", action_id: "x", request_id: "y" })).toBe(V.cases[0].action_digest);
  });
  it("OM_21_floats_are_refused", () => {
    expect(() => canonicalize({ amount: 0.1 })).toThrow(/decimal string/);
  });
});
