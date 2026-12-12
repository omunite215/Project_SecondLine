export function Tag({ v }: { v: string }) {
  return <span className={`tag ${v}`}>{v.replaceAll("_", " ").toLowerCase()}</span>;
}

/** Machine strings (digests, ids) in monospace; long digests shortened with the full value in the title. */
export function Mono({ v, full = false }: { v: string; full?: boolean }) {
  const short = !full && v.length > 24 ? `${v.slice(0, 15)}…${v.slice(-6)}` : v;
  return <span className="mono" title={v}>{short}</span>;
}

export function When({ at }: { at: string }) {
  const d = new Date(at);
  return <time dateTime={at} title={at}>{d.toISOString().replace("T", " ").slice(0, 16)} UTC</time>;
}

// Golden rule 10: every number and timeline carries a provenance label. The review API does not serve the run
// manifest's SIMULATED / SCRIPTED / REAL LLM RUN label yet, so review pages say VERIFY rather than guess one; eval pages
// pass the label the eval API serves.
export function Provenance({ v }: { v?: string }) {
  if (v) return <span className="label" data-provenance>{v.replaceAll("_", " ")}</span>;
  return (
    <span className="label" data-provenance
      title="Provenance not served by the review API yet: check the run manifest (SIMULATED / SCRIPTED / REAL LLM RUN)">VERIFY</span>
  );
}
