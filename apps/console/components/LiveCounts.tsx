"use client";
// SH-16: the overview's counts. The server render supplies the first values; TanStack Query then re-reads
// /api/overview every 15 s (and on focus) so the numbers stay current while the demo runs. A refused count stays n/a.
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { CountingNumber } from "@/components/animate-ui/primitives/texts/counting-number";
import { Provenance } from "@/components/bits";
import type { Count, OverviewCounts } from "@/lib/overview";
import { overviewQuery } from "@/lib/queries";

const TILES: { key: keyof OverviewCounts; label: string; href: string }[] = [
  { key: "held", label: "holds waiting for a checker", href: "/approvals" },
  { key: "runs", label: "agent runs", href: "/runs" },
  { key: "halted", label: "runs halted by a control", href: "/runs" },
  { key: "openBreaks", label: "open breaks in recent runs", href: "/breaks" },
];

// `at` is stamped by the server render so the first client render shows the same time (no hydration mismatch).
export function LiveCounts({ initial, at: servedAt }: { initial: OverviewCounts; at: number }) {
  const q = useQuery({ ...overviewQuery, initialData: initial, initialDataUpdatedAt: servedAt });
  const at = new Date(q.dataUpdatedAt).toISOString().slice(11, 19);
  return (
    <section id="tour-stats" aria-labelledby="now" className="mt-8">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="now" className="m-0 flex items-center gap-2">In the ledger now <Provenance /></h2>
        <p className="m-0 text-sm text-ink-2" role="status">
          {q.isError ? "Refresh failed; showing the last counts" : `Updated ${at} UTC`}{q.isFetching ? " · refreshing" : ""}
        </p>
      </div>
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-2xl border border-rule bg-rule lg:grid-cols-4">
        {TILES.map((t) => <Tile key={t.key} c={q.data[t.key]} label={t.label} href={t.href} />)}
      </div>
    </section>
  );
}

function Tile({ c, label, href }: { c: Count; label: string; href: string }) {
  return (
    <Link href={href} className="group bg-surface px-5 py-5 no-underline transition-colors duration-150 hover:bg-band">
      <span className="block text-[2.25rem] leading-none font-semibold tabular-nums text-ink">
        {c.n === null ? <span className="text-reject" title="The review API refused this count">n/a</span>
          : <><CountingNumber number={c.n} />{c.more ? "+" : ""}</>}
      </span>
      <span className="mt-2 block text-sm text-ink-2 group-hover:text-ink">{label}</span>
    </Link>
  );
}
