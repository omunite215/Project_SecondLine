"use client";
// SH-16: the rail's sections. The animate-ui Highlight slides one marker to the hovered link and back to the current page.
import { Highlight, HighlightItem } from "@/components/animate-ui/primitives/effects/highlight";
import { Bot, FlaskConical, Gauge, Inbox, Scale, Workflow } from "lucide-react";
import Link from "next/link";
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
              <span>{label}<span className="nav-hint">{hint}</span></span>
            </Link>
          </HighlightItem>
        ))}
      </Highlight>
      </ul>
    </nav>
  );
}
