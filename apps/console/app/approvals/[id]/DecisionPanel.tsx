"use client";
// OM-21 T-UI-01 + SH-16: the checker's decision. TanStack Form holds the reason code and checks it before anything is
// sent (a hint); the server action checks it again and the ledger enforces every rule (checker role, checker ≠ maker,
// digest, single use, expiry). The decision binds this digest only.
import { useForm } from "@tanstack/react-form";
import { AnimatePresence, motion } from "motion/react";
import { Check, X } from "lucide-react";
import { startTransition, useActionState, useEffect, useRef, useState } from "react";
import { Refusal } from "@/components/Refusal";
import { FieldError } from "@/components/ui/FieldError";
import { reasonError } from "@/lib/forms";
import { BASE } from "@/lib/motion";
import { DECISION_REASONS } from "@/lib/reasons";
import { decide } from "./actions";

type Decision = "APPROVE" | "REJECT";

export function DecisionPanel({ approvalId, digest, maker, me }: { approvalId: string; digest: string; maker: string; me: string }) {
  const [state, action, pending] = useActionState(decide, undefined);
  const [attempt, setAttempt] = useState(0); // a new submit hides the previous server answer until the next one arrives
  const [answered, setAnswered] = useState(0);
  const approve = useRef<HTMLButtonElement>(null);
  const reject = useRef<HTMLButtonElement>(null);
  const form = useForm({
    defaultValues: { reason_code: "", decision: "" as Decision | "" },
    onSubmit: ({ value }) => {
      const fd = new FormData();
      fd.set("approval_id", approvalId);
      fd.set("action_digest", digest);
      fd.set("decision", value.decision);
      fd.set("reason_code", value.reason_code);
      startTransition(() => action(fd));
    },
  });
  useEffect(() => { if (state) setAnswered(attempt); }, [state]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea") || e.metaKey || e.ctrlKey) return;
      if (e.key === "a") approve.current?.focus();
      if (e.key === "r") reject.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const showServer = !pending && answered === attempt;
  return (
    <AnimatePresence mode="wait" initial={false}>
      {state?.done ? (
        <motion.div key="done" className="panel" role="status" aria-live="polite"
          initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={BASE}>
          <h2>Decision recorded</h2>
          <p><span className={`tag ${state.done.status}`}>{state.done.status.toLowerCase()}</span> by <span className="mono">{state.done.decision?.checker_id}</span>, reason <span className="mono">{state.done.decision?.reason_code}</span>.</p>
          <p className="muted">The ledger stored it; reload to re-read it from the review API.</p>
        </motion.div>
      ) : (
        <motion.form key="form" className="panel" aria-label="Decide this hold" exit={{ opacity: 0, y: -6 }} transition={BASE}
          onSubmit={(e) => {
            e.preventDefault();
            const v = ((e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null)?.value;
            if (v !== "APPROVE" && v !== "REJECT") return;
            form.setFieldValue("decision", v);
            setAttempt((n) => n + 1);
            void form.handleSubmit();
          }}>
          <h2>Your decision</h2>
          <dl className="kv">
            <dt>Checker</dt><dd className="mono">{me} (you)</dd>
            <dt>Maker</dt><dd className="mono">{maker}</dd>
          </dl>
          {maker === me && <p className="notice">You made this hold. The ledger will refuse your decision (maker ≠ checker).</p>}
          <form.Field name="reason_code" validators={{ onSubmit: ({ value }) => reasonError(value) }}>
            {(f) => (
              <div>
                <label htmlFor="reason_code">Reason code (required)</label>
                <select id="reason_code" name="reason_code" required className="w-full" value={f.state.value}
                  onChange={(e) => f.handleChange(e.target.value)} onBlur={f.handleBlur}
                  aria-invalid={f.state.meta.errors.length > 0} aria-describedby="reason_code-error">
                  <option value="" disabled>Choose a reason…</option>
                  {DECISION_REASONS.map((r) => <option key={r} value={r}>{r.toLowerCase().replaceAll("_", " ")}</option>)}
                </select>
                <FieldError id="reason_code-error" errors={f.state.meta.errors} alert />
              </div>
            )}
          </form.Field>
          <div className="actions">
            <button ref={approve} className="approve" type="submit" name="decision" value="APPROVE" disabled={pending}>
              <Check aria-hidden size={16} strokeWidth={2} />Approve
            </button>
            <button ref={reject} className="reject" type="submit" name="decision" value="REJECT" disabled={pending}>
              <X aria-hidden size={16} strokeWidth={2} />Reject
            </button>
          </div>
          <p className="muted mt-3 text-[.82rem]"><kbd>a</kbd> / <kbd>r</kbd> focus Approve / Reject. You approve this digest only.</p>
          {showServer && state?.error && <div className="refusal" role="alert">{state.error}</div>}
          {showServer && state?.refusal && <Refusal r={state.refusal} title="The ledger refused your decision" />}
        </motion.form>
      )}
    </AnimatePresence>
  );
}
