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
