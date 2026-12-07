"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [["/approvals", "Approvals"], ["/runs", "Runs"], ["/breaks", "Breaks"], ["/validation", "Validation"], ["/lab", "Lab"]] as const;

export function NavLinks() {
  const path = usePathname();
  return (
    <nav aria-label="Sections">
      <ul>
        {LINKS.map(([href, label]) => (
          <li key={href}><Link href={href} aria-current={path.startsWith(href) ? "page" : undefined}>{label}</Link></li>
        ))}
      </ul>
    </nav>
  );
}
