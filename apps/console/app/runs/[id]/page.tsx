import Link from "next/link";
import { notFound } from "next/navigation";
import { Refusal } from "@/components/Refusal";
import { Mono, Tag, When } from "@/components/bits";
import { all, api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import { buildTrace, NOT_IN_VIEW, STAGES } from "@/lib/trace";
import { LiveTrace } from "./LiveTrace";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export default async function RunPage({ params }: { params: Promise<{ id: string }> }) {
  const s = await requireSession();
  const { id } = await params;
  if (!UUID.test(id)) notFound();
  const [run, decisions, receipts] = await Promise.all([
    api.run(s.token, id),
    all((c) => api.decisions(s.token, id, c)),
    all((c) => api.receipts(s.token, id, c)),
  ]);
  if (!run.ok) return (<><h1>Run</h1><Refusal r={run.refusal} /></>);
  const r = run.value;
  const rows = decisions.ok && receipts.ok ? buildTrace(decisions.value, receipts.value) : [];
  return (
    <>
      <p><Link href="/runs">← Runs</Link></p>
      <h1>Run <Mono v={r.run_id} /> <Tag v={r.status} /></h1>
      <p className="lede">
        Controls <b>{r.controls}</b> · agent <span className="mono">{r.agent_id}</span> · created <When at={r.created_at} /> ·{" "}
        provenance <span className="label" title="The run manifest's SIMULATED / SCRIPTED / REAL LLM RUN label is not in the review API">UNLABELLED</span>
        {r.halt_reason && <> · halted ({r.halt_reason.toLowerCase().replaceAll("_", " ")}) {r.halted_at && <When at={r.halted_at} />}</>}
      </p>
      {r.history_incomplete && <p className="notice">This run's history is incomplete (decisions before the decision log existed are missing).</p>}
      <LiveTrace runId={r.run_id} />
      {!decisions.ok && <Refusal r={decisions.refusal} title="Decision log unavailable" />}
      {!receipts.ok && <Refusal r={receipts.refusal} title="Receipts unavailable" />}
      <div role="table" aria-label="Run trace" aria-rowcount={rows.length + 1}>
        <div className="spine-head" role="row">
          <span role="columnheader">time (UTC)</span>
          {STAGES.map((st) => <span key={st} role="columnheader">{st}</span>)}
        </div>
        <ol className="spine">
          <li role="row" aria-label="Stages not in this view">
            <span role="cell" className="muted">—</span>
            {STAGES.map((st) => (
              <span key={st} role="cell" className={NOT_IN_VIEW.has(st) ? "na" : undefined}>
                {NOT_IN_VIEW.has(st) ? "not available in this view" : ""}
              </span>
            ))}
          </li>
          {rows.length === 0 && decisions.ok && receipts.ok && (
            <li role="row"><span role="cell" className="muted" style={{ gridColumn: "1 / -1" }}>No decisions or receipts yet.</span></li>
          )}
          {rows.map((x) => {
            const col = STAGES.indexOf(x.stage) + 2;
            return (
              <li key={x.key} role="row" data-stage={x.stage}>
                <span role="cell" className="mono">{x.at.slice(11, 19)}</span>
                <span role="cell" className="ev" style={{ gridColumn: `${col} / span 1` }}>
                  <span className={`tag ${x.tone}`}>{x.tone.toLowerCase().replaceAll("_", " ")}</span> {x.what}
                  {x.detail && <small>{x.detail}</small>}
                  {x.tx && <small>transaction <Mono v={x.tx} /></small>}
                </span>
                {x.receiptHash && (
                  <span role="cell" style={{ gridColumn: `${STAGES.indexOf("receipt") + 2} / span 1` }}><Mono v={x.receiptHash} /></span>
                )}
              </li>
            );
          })}
        </ol>
      </div>
    </>
  );
}
