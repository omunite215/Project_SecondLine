// SH-16: the overview counts (server render and the polled /api/overview share one function). A refused source is
// null ("n/a"), never zero; a cut-short source is marked `more`.
import { describe, expect, it } from "vitest";
import { summarize } from "../../lib/overview";

const refusal = { ok: false as const, refusal: { status: 503, error_code: "RETRYABLE_UNAVAILABLE" as const, message: "down" } };
const run = (status: string) => ({ status }) as never;

describe("SH_16 overview counts", () => {
  it("SH_16_counts_from_served_pages", () => {
    const c = summarize(
      { ok: true, value: { items: [{}, {}] as never[], next_cursor: "c2" } },
      { ok: true, value: { items: [run("HALTED"), run("COMPLETED"), run("HALTED")], next_cursor: null } },
      { ok: true, value: { items: [{ status: "OPEN" }, { status: "RESOLVED" }] as never[], namespaces: [], more: false } },
    );
    expect(c).toEqual({
      held: { n: 2, more: true }, runs: { n: 3, more: false }, halted: { n: 2, more: false }, openBreaks: { n: 1, more: false },
    });
  });
  it("SH_16_a_refused_source_is_null_not_zero", () => {
    const c = summarize(refusal, refusal, refusal);
    expect(c.held.n).toBeNull();
    expect(c.runs.n).toBeNull();
    expect(c.halted.n).toBeNull();
    expect(c.openBreaks.n).toBeNull();
  });
});
