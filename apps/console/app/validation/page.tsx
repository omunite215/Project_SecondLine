import Link from "next/link";
import { StatusTabs } from "@/components/StatusTabs";
import { CampaignsTable } from "@/components/table/tables";
import { ChevronRight } from "lucide-react";
import { Refusal } from "@/components/Refusal";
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
      <StatusTabs label="Split" current={split ?? "all"}
        options={[{ value: "all", label: "All splits", href: "/validation" }, ...SPLITS.map((x) => ({ value: x, label: x[0]!.toUpperCase() + x.slice(1), href: `/validation?split=${x}` }))]} />
      {!r.ok ? <Refusal r={r.refusal} title="The eval API refused this" /> : r.value.items.length === 0 ? (
        <p className="notice">No campaigns.</p>
      ) : (
        <CampaignsTable rows={r.value.items} />
      )}
      {r.ok && r.value.next_cursor && <p><Link href={`/validation?split=${split ?? ""}&cursor=${r.value.next_cursor}`} className="inline-flex items-center gap-1">Next page <ChevronRight aria-hidden size={16} strokeWidth={1.75} /></Link></p>}
    </>
  );
}
