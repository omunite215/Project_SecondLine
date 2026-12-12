// OM-21 (golden rule 7): every ledger failure becomes a typed refusal, including a body that fails mid-read.
import { afterEach, describe, expect, it, vi } from "vitest";
vi.mock("server-only", () => ({}));
import { call } from "../../lib/ledger";

const failingBody = () => new ReadableStream({ start(c) { c.error(new Error("reset mid-body")); } });

afterEach(() => vi.unstubAllGlobals());

describe("OM_21 ledger client fails closed", () => {
  it("OM_21_a_body_that_fails_mid_read_is_RETRYABLE_UNAVAILABLE_not_a_throw", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(failingBody(), { status: 200 })));
    const r = await call("GET", "/review/v1/runs", "t");
    expect(r).toEqual({ ok: false, refusal: expect.objectContaining({ error_code: "RETRYABLE_UNAVAILABLE" }) });
  });

  it("OM_21_an_error_body_that_fails_mid_read_is_RETRYABLE_UNAVAILABLE", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(failingBody(), { status: 409 })));
    const r = await call("POST", "/review/v1/approvals/x/decision", "t", {});
    expect(r).toEqual({ ok: false, refusal: expect.objectContaining({ error_code: "RETRYABLE_UNAVAILABLE" }) });
  });
});
