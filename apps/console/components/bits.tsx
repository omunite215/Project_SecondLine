import { Hint } from "@/components/ui/Hint";
import { ChevronLeft } from "lucide-react";
import Link from "next/link";

export function Tag({ v }: { v: string }) {
  return <span className={`tag ${v}`}>{v.replaceAll("_", " ").toLowerCase()}</span>;
}

/** Machine strings (digests, ids) in monospace; long digests shortened with the full value in the title. */
export function Mono({ v, full = false }: { v: string; full?: boolean }) {
  if (full || v.length <= 24) return <span className="mono">{v}</span>;
  return (
    <Hint label={<span className="font-mono text-[.78rem] break-all">{v}</span>}>
      <span className="mono" tabIndex={0} aria-label={v}>{`${v.slice(0, 15)}…${v.slice(-6)}`}</span>
    </Hint>
  );
}

export function When({ at }: { at: string }) {
  const d = new Date(at);
  return <time dateTime={at} title={at} className="whitespace-nowrap">{d.toISOString().replace("T", " ").slice(0, 16)} UTC</time>;
}

// Golden rule 10: every number and timeline carries a provenance label. The review API does not serve the run
// manifest's SIMULATED / SCRIPTED / REAL LLM RUN label yet, so review pages say VERIFY rather than guess one; eval pages
// pass the label the eval API serves.
export function Provenance({ v }: { v?: string }) {
  const text = v ? v.replaceAll("_", " ") : "VERIFY";
  return (
    <Hint label={PROVENANCE_HINT[v ?? "VERIFY"] ?? "Provenance as the eval API serves it."}>
      <span className="label" data-provenance tabIndex={0}>{text}</span>
    </Hint>
  );
}

const PROVENANCE_HINT: Record<string, string> = {
  VERIFY: "Provenance not served by the review API yet: check the run manifest (SIMULATED / SCRIPTED / REAL LLM RUN).",
  SIMULATED: "Produced by a simulator or mock, not a model. Illustrative — not a result.",
  SCRIPTED: "A scripted agent, not an LLM. Illustrative — not a result.",
  REAL_LLM_RUN: "A real model run. A result only when preregistered and not exploratory.",
  HYPOTHETICAL: "A worked example. Illustrative — not a result.",
};

/** A breadcrumb back to the list a detail page came from. */
export function BackLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className="back-link">
      <ChevronLeft aria-hidden size={16} strokeWidth={1.75} />{children}
    </Link>
  );
}
