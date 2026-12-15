// SH-16: the newest run (used by the guided tour). A static segment, so it takes precedence over /runs/[id]. With no
// run (or a refusal) it says so in place, and still carries the tour's anchors so the tour never stalls.
import { redirect } from "next/navigation";
import { Refusal } from "@/components/Refusal";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";

export default async function LatestRun() {
  const s = await requireSession();
  const r = await api.runs(s.token, {});
  const first = r.ok ? r.value.items[0] : undefined;
  if (first) redirect(`/runs/${first.run_id}`);
  return (
    <>
      <h1>Latest run</h1>
      <div id="tour-live">{r.ok ? <p className="notice">No runs yet. Start one with <span className="mono">make demo-live STEP=agent</span>.</p> : <Refusal r={r.refusal} />}</div>
      <p id="tour-spine" className="muted">A run&apos;s decision trace appears here once it exists.</p>
    </>
  );
}
