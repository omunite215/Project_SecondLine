import { explain, type Refusal as R } from "@/lib/errors";

/** The ledger's refusal as it answered: typed code, its message, and a plain sentence. Never softened into a result. */
export function Refusal({ r, title = "The ledger refused this" }: { r: R; title?: string }) {
  return (
    <div className="refusal" role="alert">
      <div><b>{title}:</b> <strong>{r.error_code}</strong>{r.status ? <span className="muted"> (HTTP {r.status})</span> : null}</div>
      <div>{r.message}</div>
      <div className="muted">{explain(r.error_code)}</div>
    </div>
  );
}
