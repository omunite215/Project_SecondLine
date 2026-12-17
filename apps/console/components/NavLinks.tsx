"use client";
// SH-16: the rail's sections. The animate-ui Highlight slides one marker to the hovered link and back to the current page.
import { Highlight, HighlightItem } from "@/components/animate-ui/primitives/effects/highlight";
import { Bot, FlaskConical, Gauge, Inbox, Scale, Workflow } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import Link from "next/link";
import { FAST } from "@/lib/motion";
import { overviewQuery } from "@/lib/queries";
import { usePathname } from "next/navigation";

const LINKS = [
  ["/", "Overview", "How one action is checked", Workflow],
  ["/approvals", "Approvals", "Holds waiting for a checker", Inbox],
  ["/runs", "Runs", "Agent runs and their traces", Bot],
  ["/breaks", "Breaks", "The reconciliation queue", Scale],
  ["/validation", "Validation", "Do the controls help?", Gauge],
  ["/lab", "Lab", "Replay under other controls", FlaskConical],
] as const;

export function NavLinks() {
  const path = usePathname();
  // Pending holds beside "Approvals": the same cached query as the overview tiles, polled every 30 s elsewhere.
  const held = useQuery({ ...overviewQuery, refetchInterval: path === "/" ? overviewQuery.refetchInterval : 30_000 }).data?.held;
  const current = LINKS.find(([href]) => (href === "/" ? path === "/" : path.startsWith(href)))?.[0] ?? null;
  return (
    <nav aria-label="Sections" id="tour-nav">
      <ul>
      <Highlight className="inset-0 rounded-lg bg-vault-2 shadow-[inset_3px_0_0_var(--color-teal)]" value={current} hover click={false}
        controlledItems mode="children">
        {LINKS.map(([href, label, hint, Icon]) => (
          <HighlightItem key={href} value={href} as="li">
            <Link href={href} aria-current={href === current ? "page" : undefined}>
              <Icon aria-hidden size={18} strokeWidth={1.8} className="shrink-0" />
              <span className="min-w-0 flex-1">{label}<span className="nav-hint">{hint}</span></span>
              {href === "/approvals" && held?.n ? (
                <AnimatePresence mode="popLayout" initial={false}>
                  <motion.span key={held.n} className="nav-count" initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: 4 }} transition={FAST} aria-label={`${held.n}${held.more ? "+" : ""} pending (provenance VERIFY)`} title="Pending holds from the review API. Provenance VERIFY: check the run manifest.">
                    {held.n}{held.more ? "+" : ""}
                  </motion.span>
                </AnimatePresence>
              ) : null}
            </Link>
          </HighlightItem>
        ))}
      </Highlight>
      </ul>
    </nav>
  );
}
