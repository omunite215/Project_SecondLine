"use client";
import { useActionState, useEffect, useRef } from "react";
import { Refusal } from "@/components/Refusal";
import { DECISION_REASONS } from "@/lib/reasons";
import { decide } from "./actions";

export function DecisionPanel({ approvalId, digest, maker, me }: { approvalId: string; digest: string; maker: string; me: string }) {
  const [state, action, pending] = useActionState(decide, undefined);
  const approve = useRef<HTMLButtonElement>(null);
  const reject = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea") || e.metaKey || e.ctrlKey) return;
      if (e.key === "a") approve.current?.focus();
      if (e.key === "r") reject.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (state?.done) {
    const d = state.done.decision;
    return (
      <div className="panel" role="status" aria-live="polite">
        <h2>Decision recorded</h2>
        <p><span className={`tag ${state.done.status}`}>{state.done.status.toLowerCase()}</span> by <span className="mono">{d?.checker_id}</span>, reason <span className="mono">{d?.reason_code}</span>.</p>
        <p className="muted">The ledger stored it; reload to re-read it from the review API.</p>
      </div>
    );
  }
  return (
    <form className="panel" action={action} aria-label="Decide this hold">
      <h2>Your decision</h2>
      <dl className="kv">
        <dt>Checker</dt><dd className="mono">{me} (you)</dd>
        <dt>Maker</dt><dd className="mono">{maker}</dd>
      </dl>
      {maker === me && <p className="notice">You made this hold. The ledger will refuse your decision (maker ≠ checker).</p>}
      <input type="hidden" name="approval_id" value={approvalId} />
      <input type="hidden" name="action_digest" value={digest} />
      <label htmlFor="reason_code">Reason code (required)</label>
      <select id="reason_code" name="reason_code" required defaultValue="">
        <option value="" disabled>Choose a reason…</option>
        {DECISION_REASONS.map((r) => <option key={r} value={r}>{r.toLowerCase().replaceAll("_", " ")}</option>)}
      </select>
      <div className="actions">
        <button ref={approve} className="approve" type="submit" name="decision" value="APPROVE" disabled={pending}>Approve</button>
        <button ref={reject} className="reject" type="submit" name="decision" value="REJECT" disabled={pending}>Reject</button>
      </div>
      <p className="muted" style={{ fontSize: ".82rem" }}><kbd>a</kbd> / <kbd>r</kbd> focus Approve / Reject. You approve this digest only.</p>
      {state?.error && <div className="refusal" role="alert">{state.error}</div>}
      {state?.refusal && <Refusal r={state.refusal} title="The ledger refused your decision" />}
    </form>
  );
}
