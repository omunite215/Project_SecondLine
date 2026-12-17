import Link from "next/link";
import { notFound } from "next/navigation";
import { Refusal } from "@/components/Refusal";
import { BackLink, Mono, Provenance, Tag } from "@/components/bits";
import { evalApi } from "@/lib/eval";
import { requireVerifiedSession } from "@/lib/verify";
import { MODE_TEXT } from "@/lib/validation";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export default async function Replay({ params }: { params: Promise<{ id: string }> }) {
  await requireVerifiedSession();
  const { id } = await params;
  if (!UUID.test(id)) notFound();
  const r = await evalApi.replay(id);
  if (!r.ok) return (<><h1>Replay</h1><Refusal r={r.refusal} title="The eval API refused this" /></>);
  const j = r.value;
  const m = MODE_TEXT[j.mode];
  const done = j.status === "COMPLETED"; // before that, snapshot_verified and diff are not conclusions yet
  return (
    <>
      <p><BackLink href="/lab">Lab</BackLink></p>
      <h1>{m.name} <Tag v={j.status} /> <Provenance v={j.provenance} /></h1>
      <p className="mode-banner"><b>{m.name}</b>: {m.says}. {m.doesNot}</p>
      {j.caveat && <p className="notice" data-testid="replay-caveat">Caveat: {j.caveat}</p>}
      <p className="lede">
        Source run <Mono v={j.source_run_id} /> · initial snapshot <Mono v={j.initial_snapshot_hash} />{" "}
        {!done ? <span className="muted">(checked when the replay completes)</span> : j.snapshot_verified ? <Tag v="VERIFIED" /> : <Tag v="NOT_VERIFIED" />}
      </p>
      <section aria-labelledby="legs"><h2 id="legs">Legs</h2>
        <table className="gb" aria-label="Legs">
          <thead><tr><th>Target</th><th>Controls</th><th>Policy bundle</th>{j.mode === "PAIRED_LIVE" && <><th>Run</th><th className="num">Replicate</th></>}<th className="num">Allowed</th><th className="num">Denied</th><th className="num">Committed</th><th>Final state</th></tr></thead>
          <tbody>{j.legs.map((l, i) => (
            <tr key={`${l.label}/${l.replicate ?? i}`}>
              <td>{l.label}</td><td>{l.controls ?? "—"}</td><td>{l.policy_bundle_hash ? <Mono v={l.policy_bundle_hash} /> : "—"}</td>
              {j.mode === "PAIRED_LIVE" && <><td>{l.run_id ? <Mono v={l.run_id} /> : "—"}</td><td className="num">{l.replicate ?? "—"}</td></>}
              <td className="num">{l.allowed}</td><td className="num">{l.denied}</td><td className="num">{l.committed}</td><td><Mono v={l.final_state_hash} /></td>
            </tr>
          ))}</tbody>
        </table>
      </section>
      <section aria-labelledby="diff"><h2 id="diff">State diff against the source run</h2>
        {!done ? (
          <p className="notice" role="status">Replay {j.status.toLowerCase()}. No diff until the replay completes{j.status === "FAILED" ? "; a failed replay has none" : "; reload to check"}{j.error_code ? ` (${j.error_code})` : ""}.</p>
        ) : !j.snapshot_verified ? (
          <p className="refusal" role="alert">The initial snapshot did not re-hash to its recorded value, so this replay did not start from the source run&apos;s state. Its diff is not shown (T-EVAL-03).</p>
        ) : !j.diff ? (
          <p className="refusal" role="alert">The completed replay carries no diff, which its contract requires. Nothing is shown rather than an empty diff.</p>
        ) : j.diff.length === 0 ? <p className="muted">No differences.</p> : (
          <table className="gb" aria-label="State diff">
            <thead><tr><th>Kind</th><th>Key</th><th>Target</th><th className="num">Source run</th><th className="num">Replay</th></tr></thead>
            <tbody>{j.diff.map((d, i) => (
              <tr key={i}><td>{d.kind.toLowerCase().replaceAll("_", " ")}</td><td className="mono">{d.key}</td><td>{d.leg_label}</td><td className="num mono">{d.source}</td><td className="num mono">{d.replay}</td></tr>
            ))}</tbody>
          </table>
        )}
      </section>
    </>
  );
}
