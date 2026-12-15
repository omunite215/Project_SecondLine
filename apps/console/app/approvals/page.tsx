import Link from "next/link";
import { KeyTable } from "@/components/KeyTable";
import { Refusal } from "@/components/Refusal";
import { Mono, Provenance, Tag, When } from "@/components/bits";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import type { ApprovalStatus } from "@/lib/types";

const STATUSES: ApprovalStatus[] = ["PENDING", "APPROVED", "REJECTED", "EXPIRED"];

export default async function Approvals({ searchParams }: { searchParams: Promise<{ status?: string; cursor?: string }> }) {
  const s = await requireSession();
  const p = await searchParams;
  const status = STATUSES.includes(p.status as ApprovalStatus) ? p.status : p.status === "all" ? undefined : "PENDING";
  const r = await api.approvals(s.token, { status, cursor: p.cursor });
  return (
    <>
      <h1 id="tour-approvals">Approvals <Provenance /></h1>
      <p className="lede">
        Actions the agent proposed that policy held for a checker (maker-checker, ADR-021). A decision binds the action
        digest; a changed action needs a new hold. {s.role === "checker" ? "You can decide holds you did not make." : "Your role reads only; checkers decide."}
      </p>
      <form className="filters" method="get">
        <div>
          <label htmlFor="status">Status</label>
          <select id="status" name="status" defaultValue={status ?? "all"}>
            {STATUSES.map((x) => <option key={x} value={x}>{x.toLowerCase()}</option>)}
            <option value="all">all</option>
          </select>
        </div>
        <button type="submit">Show</button>
      </form>
      <div id="tour-approvals-list">
      {!r.ok ? <Refusal r={r.refusal} /> : r.value.items.length === 0 ? (
        <p className="notice">No {status?.toLowerCase() ?? ""} holds.</p>
      ) : (
        <KeyTable caption={`${r.value.items.length} hold(s)`}>
          <thead><tr><th>Status</th><th>Approval</th><th>Action</th><th>Break</th><th>Maker</th><th>Requested</th><th>Expires</th><th>Digest</th></tr></thead>
          <tbody>
            {r.value.items.map((a) => (
              <tr key={a.request.approval_id}>
                <td><Tag v={a.status} /></td>
                <td><Link href={`/approvals/${a.request.approval_id}`}><Mono v={a.request.approval_id} /></Link></td>
                <td>{a.held_action ? `${a.held_action.type.toLowerCase().replaceAll("_", " ")} · ${a.held_action.reason_code.toLowerCase().replaceAll("_", " ")}` : <span className="muted">not shown (held before 2.13.0)</span>}</td>
                <td className="mono">{a.held_action?.break_id ?? "—"}</td>
                <td className="mono">{a.request.maker_id}</td>
                <td><When at={a.request.requested_at} /></td>
                <td><When at={a.request.expires_at} /></td>
                <td><Mono v={a.request.action_digest} /></td>
              </tr>
            ))}
          </tbody>
        </KeyTable>
      )}
      </div>
      {r.ok && r.value.next_cursor && (
        <p><Link href={`/approvals?status=${status ?? "all"}&cursor=${r.value.next_cursor}`}>Next page →</Link></p>
      )}
    </>
  );
}
