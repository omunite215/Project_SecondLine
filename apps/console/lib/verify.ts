import "server-only";
// OM-22 SEC: the eval API takes no token (draft, handoff Q4), so a cookie alone must never reach it. Before any eval call
// the console proves the reviewer token with the ledger (an authenticated one-item read), once per request, and fails
// closed: no proof → no eval data. Review pages need no extra check: the ledger verifies the bearer on every call.
// Follow-up: a dedicated `GET /review/v1/me` route (contract change) would replace the read.
import { cache } from "react";
import { redirect } from "next/navigation";
import { call } from "./ledger";
import { session, type Session } from "./session";

export const verifiedSession = cache(async (): Promise<Session | null> => {
  const s = await session();
  if (!s) return null;
  const r = await call<unknown>("GET", "/review/v1/runs?limit=1", s.token);
  return r.ok ? s : null;
});

export async function requireVerifiedSession(): Promise<Session> {
  const s = await verifiedSession();
  if (!s) redirect("/login");
  return s;
}
