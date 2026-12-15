import Link from "next/link";
import { KeyTable } from "@/components/KeyTable";
import { Refusal } from "@/components/Refusal";
import { Mono, Provenance, Tag, When } from "@/components/bits";
import { evalApi } from "@/lib/eval";
import { requireVerifiedSession } from "@/lib/verify";

const SPLITS = ["dev", "eval", "blind"] as const;

export default async function Validation({ searchParams }: { searchParams: Promise<{ split?: string; cursor?: string }> }) {
  await requireVerifiedSession();
  const p = await searchParams;
  const split = SPLITS.find((x) => x === p.split);
  const r = await evalApi.campaigns({ split, cursor: p.cursor });
  return (
    <>
      <h1 id="tour-validation">Validation</h1>
      <p className="lede">
        Campaigns the runner graded against hidden truth (served after grading only, ADR-015). Each number carries the
        campaign&apos;s provenance; only a preregistered REAL LLM RUN is a result.
      </p>
      <form className="filters" method="get">
        <div>
          <label htmlFor="split">Split</label>
          <select id="split" name="split" defaultValue={split ?? ""}>
            <option value="">all</option>
            {SPLITS.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </div>
        <button type="submit">Show</button>
      </form>
      {!r.ok ? <Refusal r={r.refusal} title="The eval API refused this" /> : r.value.items.length === 0 ? (
        <p className="notice">No campaigns.</p>
      ) : (
        <KeyTable caption={`${r.value.items.length} campaign(s)`}>
          <thead><tr><th>Campaign</th><th>Title</th><th>Split</th><th>Provenance</th><th>Status</th><th>Arms</th><th className="num">Graded / planned</th><th>Created</th></tr></thead>
          <tbody>
            {r.value.items.map((c) => (
              <tr key={c.campaign_id}>
                <td><Link href={`/validation/${c.campaign_id}`}><Mono v={c.campaign_id} /></Link></td>
                <td>{c.title}{c.exploratory ? <> <span className="label">EXPLORATORY</span></> : null}</td>
                <td>{c.split}</td>
                <td><Provenance v={c.provenance} /></td>
                <td><Tag v={c.status} /></td>
                <td className="mono">{c.arms.map((a) => a.arm_id).join(", ")}</td>
                <td className="num">{c.runs_graded} / {c.runs_planned}</td>
                <td><When at={c.created_at} /></td>
              </tr>
            ))}
          </tbody>
        </KeyTable>
      )}
      {r.ok && r.value.next_cursor && <p><Link href={`/validation?split=${split ?? ""}&cursor=${r.value.next_cursor}`}>Next page →</Link></p>}
    </>
  );
}
