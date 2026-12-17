import { randomUUID } from "node:crypto";
import Link from "next/link";
import { Refusal } from "@/components/Refusal";
import { BackLink, Mono, Provenance, Tag } from "@/components/bits";
import { evalApi } from "@/lib/eval";
import { requireVerifiedSession } from "@/lib/verify";
import { runsAreOpen } from "@/lib/validation";
import { LabForm } from "./LabForm";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export default async function Lab({ searchParams }: { searchParams: Promise<{ campaign?: string }> }) {
  await requireVerifiedSession();
  const { campaign } = await searchParams;
  return (
    <>
      <h1 id="tour-lab">Counterfactual lab</h1>
      <p className="lede">
        Replay a graded run under other controls. The two modes answer different questions (ADR-007), so a replay is
        always one mode, named on every view. Held-out (eval, blind) campaigns appear here only once analyzed.
      </p>
      {campaign && UUID.test(campaign) ? <Pick campaign={campaign} /> : <Campaigns />}
    </>
  );
}

async function Campaigns() {
  const r = await evalApi.campaigns();
  if (!r.ok) return <Refusal r={r.refusal} title="The eval API refused this" />;
  return (
    <ul>{r.value.items.filter(runsAreOpen).map((c) => (
      <li key={c.campaign_id}><Link href={`/lab?campaign=${c.campaign_id}`}>{c.title}</Link> <Tag v={c.status} /> <Provenance v={c.provenance} /></li>
    ))}</ul>
  );
}

async function Pick({ campaign }: { campaign: string }) {
  const c = await evalApi.campaign(campaign);
  if (!c.ok) return <Refusal r={c.refusal} title="The eval API refused this" />;
  if (!runsAreOpen(c.value)) {
    return <p className="notice" role="status">{c.value.title} is a held-out ({c.value.split}) campaign that is not analyzed yet. Its runs are not shown or replayed before the preregistered analysis (golden rule 5).</p>;
  }
  const runs = await evalApi.runs(campaign);
  if (!runs.ok) return <Refusal r={runs.refusal} title="The eval API refused the runs" />;
  const graded = runs.value.items.filter((r) => r.status === "GRADED");
  return (
    <>
      <p><BackLink href="/lab">Campaigns</BackLink> · {c.value.title} <Mono v={c.value.campaign_id} /> <Provenance v={c.value.provenance} /></p>
      {graded.length === 0 ? <p className="notice">No graded runs in this campaign yet; only graded runs replay.</p>
        : <LabForm runs={graded} idempotencyKey={randomUUID()} />}
    </>
  );
}
