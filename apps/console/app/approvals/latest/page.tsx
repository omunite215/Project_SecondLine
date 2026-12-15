// SH-16: the newest pending hold, else the newest hold (used by the guided tour). A static segment, so it takes
// precedence over /approvals/[id]. With no hold (or a refusal) it says so in place, and still carries the tour's anchors.
import { redirect } from "next/navigation";
import { Refusal } from "@/components/Refusal";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";

export default async function LatestHold() {
  const s = await requireSession();
  const pending = await api.approvals(s.token, { status: "PENDING" });
  const any = pending.ok && pending.value.items.length ? pending : await api.approvals(s.token, {});
  const first = any.ok ? any.value.items[0] : undefined;
  if (first) redirect(`/approvals/${first.request.approval_id}`);
  return (
    <>
      <h1>Latest hold</h1>
      <div id="tour-held">{any.ok ? <p className="notice">No holds yet: nothing has needed a checker.</p> : <Refusal r={any.refusal} />}</div>
      <p id="tour-binding" className="muted">A hold&apos;s binding (digest, state version, expiry) appears here.</p>
      <p id="tour-decision" className="muted">A checker&apos;s Approve / Reject panel appears here.</p>
    </>
  );
}
