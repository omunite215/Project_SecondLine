import Link from "next/link";
import { RunsTable } from "@/components/table/tables";
import { ChevronRight } from "lucide-react";
import { Refusal } from "@/components/Refusal";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";

export default async function Runs({ searchParams }: { searchParams: Promise<{ cursor?: string }> }) {
  const s = await requireSession();
  const { cursor } = await searchParams;
  const r = await api.runs(s.token, { cursor });
  return (
    <>
      <h1>Runs</h1>
      <p className="lede">Agent runs, newest first. Open one to read its decisions and receipts in order.</p>
      <div id="tour-runs">
      {!r.ok ? <Refusal r={r.refusal} /> : r.value.items.length === 0 ? <p className="notice">No runs yet.</p> : (
        <RunsTable rows={r.value.items} />
      )}
      </div>
      {r.ok && r.value.next_cursor && <p><Link href={`/runs?cursor=${r.value.next_cursor}`} className="inline-flex items-center gap-1">Next page <ChevronRight aria-hidden size={16} strokeWidth={1.75} /></Link></p>}
    </>
  );
}
