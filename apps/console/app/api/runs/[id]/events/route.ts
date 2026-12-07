// OM-21: EventSource cannot send Authorization, so the console server proxies the ledger's run stream with the bearer
// from the httpOnly cookie. The token never reaches the browser; the stream is passed through unchanged.
import { BASE } from "@/lib/ledger";
import { session } from "@/lib/session";

export const dynamic = "force-dynamic";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export async function GET(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const s = await session();
  if (!s) return new Response("sign in first", { status: 401 });
  if (!UUID.test(id)) return new Response("bad run id", { status: 422 });
  const headers: Record<string, string> = { Authorization: `Bearer ${s.token}`, Accept: "text/event-stream" };
  const last = req.headers.get("last-event-id");
  if (last && /^[A-Za-z0-9_:.-]{1,200}$/.test(last)) headers["Last-Event-ID"] = last;
  let up: Response;
  try {
    up = await fetch(`${BASE}/review/v1/runs/${id}/events`, { headers, cache: "no-store", signal: req.signal });
  } catch {
    return new Response("review API unavailable", { status: 503 });
  }
  if (!up.ok || !up.body) return new Response(await up.text(), { status: up.status, headers: { "Content-Type": "application/json" } });
  return new Response(up.body, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no" },
  });
}
