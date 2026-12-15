// SH-16: the overview. The trust chain first (what the system is), then live counts from the review API (what is in
// it now), then where to go. Every count links to the screen that shows its rows.
import { CountingNumber } from "@/components/animate-ui/primitives/texts/counting-number";
import { Pipeline } from "@/components/Pipeline";
import { Provenance } from "@/components/bits";
import { TourButton } from "@/components/tour/Tour";
import { breaksIn, recentNamespaces } from "@/lib/breaks";
import { api } from "@/lib/ledger";
import { requireSession } from "@/lib/session";
import Link from "next/link";

export default async function Overview() {
  const s = await requireSession();
  const [held, runs] = await Promise.all([api.approvals(s.token, { status: "PENDING" }), api.runs(s.token, {})]);
  const recent = await recentNamespaces(s.token);
  const breaks = recent.ok ? await breaksIn(s.token, recent.value.namespaces, recent.value.more) : recent;
  const open = breaks.ok ? breaks.value.items.filter((b) => b.status !== "RESOLVED").length : null;

  const stats: { label: string; href: string; n: number | null; more?: boolean }[] = [
    { label: "holds waiting for a checker", href: "/approvals", n: held.ok ? held.value.items.length : null, more: held.ok && !!held.value.next_cursor },
    { label: "agent runs", href: "/runs", n: runs.ok ? runs.value.items.length : null, more: runs.ok && !!runs.value.next_cursor },
    { label: "runs halted by a control", href: "/runs", n: runs.ok ? runs.value.items.filter((r) => r.status === "HALTED").length : null },
    { label: "open breaks in recent runs", href: "/breaks", n: open, more: breaks.ok && breaks.value.more },
  ];

  return (
    <>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1>Overview</h1>
          <p className="lede mb-0">
            An LLM agent investigates cash and position breaks for one fictional bank. This console is where people check
            what it did: approve what it may not do alone, read every decision, and compare control settings.
          </p>
        </div>
        <TourButton className="flex items-center gap-2 border-teal bg-teal px-4 py-2 text-white hover:bg-[#0d8c7f]">
          Take the guided tour
        </TourButton>
      </div>

      <Pipeline />

      <section id="tour-stats" aria-labelledby="now" className="mt-8">
        <h2 id="now" className="flex items-center gap-2">In the ledger now <Provenance /></h2>
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-rule bg-rule lg:grid-cols-4">
          {stats.map((x) => (
            <Link key={x.label} href={x.href} className="group bg-surface px-5 py-4 no-underline hover:bg-teal-soft">
              <span className="block text-[2.2rem] leading-none font-[750] tracking-tight tabular-nums text-ink">
                {x.n === null ? <span className="text-reject" title="The review API refused this count">n/a</span>
                  : <><CountingNumber number={x.n} />{x.more ? "+" : ""}</>}
              </span>
              <span className="mt-1.5 block text-sm text-ink-2 group-hover:text-ink">{x.label}</span>
            </Link>
          ))}
        </div>
      </section>
    </>
  );
}
