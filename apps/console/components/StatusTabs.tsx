"use client";
// SH-16: a filter that is a set of links (the URL stays the source of truth, so back/forward and sharing work). The
// animate-ui Highlight slides one marker to the hovered option and back to the current one.
import { Highlight, HighlightItem } from "@/components/animate-ui/primitives/effects/highlight";
import Link from "next/link";

export function StatusTabs({ label, options, current }: { label: string; options: { value: string; label: string; href: string }[]; current: string }) {
  return (
    <nav aria-label={label} className="mb-4">
      <ul className="inline-flex gap-1 rounded-xl border border-rule-soft bg-surface p-1">
        <Highlight className="inset-0 rounded-lg bg-teal-soft" value={current} hover click={false} controlledItems mode="children">
          {options.map((o) => (
            <HighlightItem key={o.value} value={o.value} as="li">
              <Link href={o.href} aria-current={o.value === current ? "page" : undefined}
                className="relative block rounded-lg px-3 py-1.5 text-sm text-ink-2 no-underline aria-[current=page]:font-semibold aria-[current=page]:text-ink">
                {o.label}
              </Link>
            </HighlightItem>
          ))}
        </Highlight>
      </ul>
    </nav>
  );
}
