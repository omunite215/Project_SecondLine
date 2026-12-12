// OM-22 REQ-015: the validation package passes through the console only if its bytes hash to the package_sha256 the
// eval API published for it; otherwise 502 and no bytes (fail closed). Reviewers whose token the ledger accepts only.
import { createHash } from "node:crypto";
import { EVAL_BASE, evalApi } from "@/lib/eval";
import { verifiedSession } from "@/lib/verify";

export const dynamic = "force-dynamic";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const MAX = 64 * 1024 * 1024;

export async function GET(_: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!(await verifiedSession())) return new Response("sign in first", { status: 401 });
  if (!UUID.test(id)) return new Response("bad campaign id", { status: 422 });
  const st = await evalApi.exportStatus(id);
  if (!st.ok) return new Response(null, { status: st.refusal.status || 503 });
  if (st.value.status !== "READY" || !st.value.package_sha256) return new Response("export not ready", { status: 409 });
  let bytes: Buffer;
  try {
    const up = await fetch(`${EVAL_BASE}/v1/campaigns/${id}/export.zip`, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(30_000) });
    if (!up.ok || !up.body) { await up.body?.cancel().catch(() => undefined); return new Response(null, { status: up.ok ? 502 : up.status }); }
    const len = Number(up.headers.get("content-length") ?? "0");
    if (len > MAX) { await up.body?.cancel().catch(() => undefined); return new Response("package too large", { status: 502 }); }
    const chunks: Uint8Array[] = [];
    let total = 0;
    const reader = up.body!.getReader(); // stop reading at the cap, with or without a content-length
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX) { await reader.cancel().catch(() => undefined); return new Response("package too large", { status: 502 }); }
      chunks.push(value);
    }
    bytes = Buffer.concat(chunks);
  } catch {
    return new Response("eval API unavailable", { status: 503 });
  }
  const got = "sha256:" + createHash("sha256").update(bytes).digest("hex");
  if (got !== st.value.package_sha256) return new Response("package checksum does not match the published sha256", { status: 502 });
  return new Response(new Uint8Array(bytes), {
    headers: { "Content-Type": "application/zip", "Content-Disposition": `attachment; filename="validation-${id}.zip"`,
      "X-Package-Sha256": got, "Cache-Control": "no-store" },
  });
}
