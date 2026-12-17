import Link from "next/link";
import { notFound } from "next/navigation";
import { Frontier } from "@/components/Frontier";
import { Refusal } from "@/components/Refusal";
import { BackLink, Mono, Provenance, Tag, When } from "@/components/bits";
import { evalApi } from "@/lib/eval";
import { requireVerifiedSession } from "@/lib/verify";
import type { Campaign, ExportStatus, MetricsReport } from "@/lib/types";
import { hypothesisIsFinding, isFinding, reportIsFinding } from "@/lib/validation";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const pct = (level: string) => `${(Number(level) * 100).toFixed(0)}%`;

export default async function CampaignPage({ params }: { params: Promise<{ id: string }> }) {
  await requireVerifiedSession();
  const { id } = await params;
  if (!UUID.test(id)) notFound();
  const c = await evalApi.campaign(id);
  if (!c.ok) return (<><h1>Campaign</h1><Refusal r={c.refusal} title="The eval API refused this" /></>);
  const camp = c.value;
  const [m, e] = await Promise.all([evalApi.metrics(id), evalApi.exportStatus(id)]);
  return (
    <>
      <p><BackLink href="/validation">Validation</BackLink></p>
      <h1>{camp.title} <Tag v={camp.status} /> <Provenance v={camp.provenance} /></h1>
      <p className="lede">
        Campaign <Mono v={camp.campaign_id} /> · split <b>{camp.split}</b> · {camp.runs_graded} of {camp.runs_planned} runs graded ·
        config <span className="mono">{camp.config_ref}</span> (<Mono v={camp.config_hash} />)
        {camp.prereg_ref ? <> · prereg <span className="mono">{camp.prereg_ref}</span></> : <> · <span className="label">EXPLORATORY</span> (no prereg)</>}
      </p>
      <section aria-labelledby="arms"><h2 id="arms">Arms</h2>
        <table className="gb"><thead><tr><th>Arm</th><th>Strategy</th><th>Controls</th><th>Model</th></tr></thead>
          <tbody>{camp.arms.map((a) => <tr key={a.arm_id}><td className="mono">{a.arm_id}</td><td>{a.strategy}</td><td>{a.controls}</td><td className="mono">{a.model_id ?? "—"}</td></tr>)}</tbody>
        </table>
      </section>
      {!m.ok ? (
        m.refusal.error_code === "STATE_CONFLICT"
          ? <p className="notice" role="status">Not analyzed yet. Metrics, hypotheses and the frontier appear once the campaign is ANALYZED; no numbers are shown before.</p>
          : <Refusal r={m.refusal} title="The eval API refused the metrics" />
      ) : <Report r={m.value} camp={camp} />}
      <ExportPanel id={id} r={e} />
    </>
  );
}

function Report({ r, camp }: { r: MetricsReport; camp: Campaign }) {
  const finding = reportIsFinding(r, camp);
  return (
    <>
      <section aria-labelledby="metrics"><h2 id="metrics">Metrics <Provenance v={r.provenance} /></h2>
        <p className="muted">
          Analyzed <When at={r.analyzed_at} /> · CIs: {r.ci_method.replaceAll("_", " ")}, {pct(r.ci_level)}
          {r.bootstrap_resamples ? `, ${r.bootstrap_resamples} resamples` : ""}
          {r.analysis_code_hash ? <> · analysis code <Mono v={r.analysis_code_hash} /></> : null}
          {!finding && <> · <b>illustrative — not a result</b></>}
        </p>
        <table className="gb" aria-label="Metrics">
          <thead><tr><th>Metric</th><th>Arm</th><th>vs</th><th className="num">Estimate</th><th className="num">{pct(r.ci_level)} CI</th><th className="num">Scenarios</th><th className="num">Runs</th><th>Provenance</th></tr></thead>
          <tbody>
            {r.metrics.map((x) => (
              <tr key={`${x.metric_id}/${x.arm_id}/${x.contrast_arm_id ?? ""}`}>
                <td className="mono">{x.metric_id}{x.note ? <span className="muted"> · {x.note}</span> : null}</td>
                <td className="mono">{x.arm_id}</td>
                <td className="mono">{x.contrast_arm_id ?? "—"}</td>
                <td className="num">{x.estimate}</td>
                <td className="num">{x.ci_low && x.ci_high ? `[${x.ci_low}, ${x.ci_high}]` : <span className="muted">no CI: {x.no_ci_reason}</span>}</td>
                <td className="num">{x.n_scenarios}</td>
                <td className="num">{x.n_runs}</td>
                <td><Provenance v={x.provenance} />{x.exploratory ? <> <span className="label">EXPLORATORY</span></> : null}{!(finding && isFinding(x.provenance, x.exploratory)) && <span className="muted"> not a result</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section aria-labelledby="hyps"><h2 id="hyps">Hypotheses</h2>
        {r.hypotheses.length === 0 ? <p className="muted">No hypotheses in this report.</p> : r.hypotheses.map((h) => (
          <section key={h.hypothesis} className="hyp" aria-label={h.hypothesis}>
            <h3>{h.hypothesis} <Tag v={h.status} /> {hypothesisIsFinding(r, h, camp) ? null : <span className="label">illustrative — not a result</span>}</h3>
            <ul>{h.criteria.map((k) => (
              <li key={k.criterion}>{k.met === null ? "not evaluable" : k.met ? "met" : "not met"} — {k.criterion}{k.metric_id ? <span className="mono"> ({k.metric_id})</span> : null}</li>
            ))}</ul>
            <p className="muted">Prereg <span className="mono">{h.prereg_ref}</span>{h.amendment_refs?.length ? <> · amendments {h.amendment_refs.map((a) => <span key={a} className="mono">{a} </span>)}</> : null}</p>
          </section>
        ))}
      </section>
      {r.frontier && (
        <section aria-labelledby="frontier"><h2 id="frontier">Safe automation vs risk (MET-12) <Provenance v={r.provenance} />{!finding && <> <span className="label">illustrative — not a result</span></>}</h2>
          <Frontier f={r.frontier} />
        </section>
      )}
    </>
  );
}

function ExportPanel({ id, r }: { id: string; r: Awaited<ReturnType<typeof evalApi.exportStatus>> }) {
  return (
    <section aria-label="Evidence export" className="panel">
      <h2>Evidence export</h2>
      {!r.ok ? <Refusal r={r.refusal} title="The eval API refused the export status" /> : <ExportBody id={id} x={r.value} />}
    </section>
  );
}

function ExportBody({ id, x }: { id: string; x: ExportStatus }) {
  const v = x.chain_verification;
  return (
    <>
      <dl className="kv">
        <dt>Package</dt><dd><Tag v={x.status} /></dd>
        {x.package_sha256 && <><dt>sha256</dt><dd><Mono v={x.package_sha256} full /></dd></>}
        {x.size_bytes !== undefined && <><dt>Size</dt><dd>{x.size_bytes} bytes</dd></>}
        {x.built_at && <><dt>Built</dt><dd><When at={x.built_at} /></dd></>}
        <dt>Receipt chain</dt>
        <dd><Tag v={v.status} />{v.runs_verified !== undefined ? ` ${v.runs_verified} runs verified, ${v.runs_failed ?? 0} failed` : ""}
          {v.checkpoint_anchored === true ? " · checkpoint anchored" : v.checkpoint_anchored === false ? " · no trusted checkpoint: weak tamper evidence (§12)" : ""}
          {v.verifier_version ? <span className="muted"> · verifier {v.verifier_version}</span> : null}</dd>
      </dl>
      {x.files && x.files.length > 0 && (
        <table className="gb"><thead><tr><th>File</th><th>sha256</th></tr></thead>
          <tbody>{x.files.map((f) => <tr key={f.path}><td className="mono">{f.path}</td><td><Mono v={f.sha256} /></td></tr>)}</tbody>
        </table>
      )}
      {x.status === "READY" && x.package_sha256
        ? <p><a href={`/api/campaigns/${id}/export.zip`} download>Download package</a> <span className="muted">(the console checks its sha256 before passing it on)</span></p>
        : <p className="muted">No download until the package is READY.</p>}
    </>
  );
}
