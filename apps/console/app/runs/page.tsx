import Link from "next/link";
import { KeyTable } from "@/components/KeyTable";
import { Refusal } from "@/components/Refusal";
import { Mono, Provenance, Tag, When } from "@/components/bits";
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
        <KeyTable caption={`${r.value.items.length} run(s)`}>
          <thead><tr><th>Run</th><th>Controls</th><th>Status</th><th>Agent</th><th>Created</th><th>Provenance</th></tr></thead>
          <tbody>
            {r.value.items.map((x) => (
              <tr key={x.run_id}>
                <td><Link href={`/runs/${x.run_id}`}><Mono v={x.run_id} /></Link></td>
                <td>{x.controls}</td>
                <td><Tag v={x.status} />{x.halt_reason && <span className="muted"> {x.halt_reason.toLowerCase().replaceAll("_", " ")}</span>}</td>
                <td className="mono">{x.agent_id}</td>
                <td><When at={x.created_at} /></td>
                <td><Provenance /></td>
              </tr>
            ))}
          </tbody>
        </KeyTable>
      )}
      </div>
      {r.ok && r.value.next_cursor && <p><Link href={`/runs?cursor=${r.value.next_cursor}`}>Next page →</Link></p>}
    </>
  );
}
