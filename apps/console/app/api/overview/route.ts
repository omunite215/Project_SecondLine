// SH-16: the overview counts for the console's own polling (TanStack Query). Counts only — no rows, ids or truth —
// read with the session's bearer on the server; the token never reaches the browser. No session → 401.
import { loadOverview } from "@/lib/breaks";
import { session } from "@/lib/session";

export const dynamic = "force-dynamic";

export async function GET() {
  const s = await session();
  if (!s) return Response.json({ error: "sign in first" }, { status: 401, headers: { "Cache-Control": "no-store" } });
  return Response.json(await loadOverview(s.token), { headers: { "Cache-Control": "no-store" } });
}
