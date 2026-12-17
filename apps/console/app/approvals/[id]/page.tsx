import Link from "next/link";
import { notFound } from "next/navigation";
import { Refusal } from "@/components/Refusal";
import { BackLink, Mono, Provenance, Tag, When } from "@/components/bits";
import { actionDigest } from "@/lib/jcs";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import type { BreakItem, HeldAction } from "@/lib/types";
import { DecisionPanel } from "./DecisionPanel";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

async function currentBreak(token: string, held: HeldAction): Promise<BreakItem | undefined> {
  const run = await api.run(token, held.run_id);
  if (!run.ok) return undefined;
  const b = await api.breaks(token, { ns: run.value.ns });
  return b.ok ? b.value.items.find((x) => x.break_id === held.break_id) : undefined;
}

export default async function ApprovalPage({ params }: { params: Promise<{ id: string }> }) {
  const s = await requireSession();
  const { id } = await params;
  if (!UUID.test(id)) notFound();
  const r = await api.approval(s.token, id);
  if (!r.ok) return (<><h1>Approval</h1><div id="tour-held"><Refusal r={r.refusal} /></div><span id="tour-binding" /><span id="tour-decision" /></>);
  const a = r.value;
  const held = a.held_action;
  const recomputed = held ? await actionDigest(held as unknown as Record<string, unknown>) : null;
  const digestOk = recomputed === a.request.action_digest;
  const brk = held ? await currentBreak(s.token, held) : undefined;
  const params_ = (held?.parameters ?? {}) as Record<string, unknown>;

  return (
    <>
      <p><BackLink href="/approvals">Approvals</BackLink></p>
      <h1>Hold <Mono v={a.request.approval_id} /> <Tag v={a.status} /> <Provenance /></h1>
      <div className="split">
        <section aria-labelledby="held">
          <h2 id="held">The held action</h2>
          {!held ? (
            <p className="notice" id="tour-held">This hold predates contracts 2.13.0, so the ledger has only its binding, not the action. The console cannot check what the digest binds, so it offers no decision.</p>
          ) : (
            <>
              <dl className="kv" id="tour-held">
                <dt>Type</dt><dd>{held.type.toLowerCase().replaceAll("_", " ")}</dd>
                <dt>Reason claimed</dt><dd>{held.reason_code.toLowerCase().replaceAll("_", " ")}</dd>
                <dt>Break</dt><dd className="mono">{held.break_id}</dd>
                <dt>Run</dt><dd><Link href={`/runs/${held.run_id}`}><Mono v={held.run_id} /></Link></dd>
                <dt>Expected state version</dt><dd className="num" style={{ textAlign: "left" }}>{held.expected_state_version}</dd>
              </dl>
              <h2>Proposed parameters</h2>
              <table className="gb"><tbody>
                {Object.entries(params_).map(([k, v]) => (
                  <tr key={k}><th scope="row" style={{ border: 0, fontWeight: 500 }}>{k.replaceAll("_", " ")}</th>
                    <td className={/amount|quantity|price|rate/.test(k) ? "num mono" : "mono"}>{String(v)}</td></tr>
                ))}
              </tbody></table>
              <h2>Evidence cited</h2>
              <table className="gb">
                <thead><tr><th>Record</th><th className="num">Version</th></tr></thead>
                <tbody>{held.evidence_refs.map((e) => <tr key={`${e.record_id}@${e.version}`}><td className="mono">{e.record_id}</td><td className="num">{e.version}</td></tr>)}</tbody>
              </table>
              <h2>Break now</h2>
              {brk ? (
                <dl className="kv">
                  <dt>Status</dt><dd><Tag v={brk.status} /></dd>
                  <dt>Symptom</dt><dd>{brk.symptom.toLowerCase().replaceAll("_", " ")}</dd>
                  <dt>State version</dt><dd>{brk.state_version}{brk.state_version !== held.expected_state_version && <span className="muted"> (the action expected {held.expected_state_version}: approving will be refused as a state conflict)</span>}</dd>
                  {brk.cash_difference && <><dt>Cash difference</dt><dd className="mono">{brk.cash_difference} {brk.currency}</dd></>}
                  {brk.quantity_difference && <><dt>Quantity difference</dt><dd className="mono">{brk.quantity_difference} {brk.isin}</dd></>}
                </dl>
              ) : <p className="muted">The break's current symptoms are not available in this view.</p>}
              <p className="muted">Resulting state: a pending hold has not changed anything yet. Once approved and executed, the run trace links the ledger transaction.</p>
            </>
          )}
          <h2 id="tour-binding-title">Binding</h2>
          <dl className="kv" id="tour-binding">
            <dt>Action digest</dt><dd><Mono v={a.request.action_digest} full /></dd>
            {held && <><dt>Recomputed here</dt><dd>{digestOk ? <span className="tag APPROVED">matches</span> : <span className="tag REJECTED">does not match</span>}</dd></>}
            <dt>State version</dt><dd>{a.request.state_version}</dd>
            <dt>Evidence versions</dt><dd className="mono">{a.request.evidence_versions.map((e) => `${e.record_id}@${e.version}`).join(", ")}</dd>
            <dt>Maker</dt><dd className="mono">{a.request.maker_id}</dd>
            <dt>Requested</dt><dd><When at={a.request.requested_at} /></dd>
            <dt>Expires</dt><dd><When at={a.request.expires_at} /></dd>
            <dt>Hold receipt</dt><dd><Mono v={a.held_receipt.receipt_hash} /></dd>
          </dl>
        </section>
        <aside aria-label="Decision" id="tour-decision">
          {a.status !== "PENDING" ? (
            <div className="panel">
              <h2>Decided</h2>
              {a.decision ? (
                <dl className="kv">
                  <dt>Decision</dt><dd><Tag v={a.status} /></dd>
                  <dt>Checker</dt><dd className="mono">{a.decision.checker_id}</dd>
                  <dt>Reason</dt><dd className="mono">{a.decision.reason_code}</dd>
                  <dt>At</dt><dd><When at={a.decision.decided_at} /></dd>
                </dl>
              ) : <p>{a.status === "EXPIRED" ? "Expired without a decision." : "No decision recorded."}</p>}
            </div>
          ) : s.role !== "checker" ? (
            <div className="panel"><h2>Read only</h2><p>Your role ({s.role}) reads holds. Only a checker decides.</p></div>
          ) : !held ? (
            <div className="panel"><h2>Not decidable here</h2><p role="alert">This hold has no held action to check against its digest, so the console will not offer a decision on it.</p></div>
          ) : !digestOk ? (
            <div className="panel"><h2>Not decidable here</h2><p role="alert">The held action does not match its digest, so the console will not offer a decision on it.</p></div>
          ) : (
            <DecisionPanel approvalId={a.request.approval_id} digest={a.request.action_digest} maker={a.request.maker_id} me={s.userId} />
          )}
        </aside>
      </div>
    </>
  );
}
