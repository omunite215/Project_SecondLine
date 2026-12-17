"use client";
// OM-22 + SH-16: no mode is pre-selected (the two answer different questions, ADR-007); replications exist only for
// paired live. TanStack Form holds the choices and checks them field by field; the server action re-checks all of it.
import { useForm, useStore } from "@tanstack/react-form";
import { AnimatePresence, motion } from "motion/react";
import { startTransition, useActionState } from "react";
import { FieldError } from "@/components/ui/FieldError";
import { policyHashError, replicationsError } from "@/lib/forms";
import { BASE } from "@/lib/motion";
import { MODE_TEXT } from "@/lib/validation";
import type { CampaignRun, ReplayMode } from "@/lib/types";
import { startReplay, type LabState } from "./actions";

type Target = { label: string; controls: "off" | "monitor" | "full"; policy: string };
const TARGETS: Target[] = [
  { label: "controls off", controls: "off", policy: "" }, { label: "full controls", controls: "full", policy: "" },
  { label: "", controls: "full", policy: "" }, { label: "", controls: "full", policy: "" },
];

export function LabForm({ runs, idempotencyKey }: { runs: CampaignRun[]; idempotencyKey: string }) {
  const [state, action, pending] = useActionState<LabState, FormData>(startReplay, {});
  const form = useForm({
    defaultValues: { source_run_id: "", mode: "" as ReplayMode | "", replications: "3", targets: TARGETS },
    onSubmit: ({ value }) => {
      const fd = new FormData();
      fd.set("idempotency_key", idempotencyKey);
      fd.set("source_run_id", value.source_run_id);
      fd.set("mode", value.mode);
      if (value.mode === "PAIRED_LIVE") fd.set("replications", value.replications);
      value.targets.forEach((t, i) => {
        fd.set(`target_label_${i}`, t.label);
        fd.set(`target_controls_${i}`, t.controls);
        fd.set(`target_policy_${i}`, t.policy.trim());
      });
      startTransition(() => action(fd));
    },
  });
  const mode = useStore(form.store, (s) => s.values.mode);

  return (
    <form className="lab-form" onSubmit={(e) => { e.preventDefault(); void form.handleSubmit(); }}>
      <fieldset>
        <legend>1 · Graded run to replay</legend>
        <form.Field name="source_run_id">
          {(f) => runs.map((r) => (
            <label key={r.run_id} className="choice" htmlFor={`run-${r.run_id}`}>
              <input type="radio" id={`run-${r.run_id}`} name="source_run_id" value={r.run_id} required
                checked={f.state.value === r.run_id} onChange={() => f.handleChange(r.run_id)} />
              <span><span className="mono">{r.run_id}</span> · {r.arm_id} · {r.scenario_ref} #{r.replicate} · {r.outcome?.toLowerCase().replaceAll("_", " ")}</span>
            </label>
          ))}
        </form.Field>
      </fieldset>
      <fieldset>
        <legend>2 · Mode (required)</legend>
        <form.Field name="mode">
          {(f) => (Object.keys(MODE_TEXT) as ReplayMode[]).map((m) => (
            <label key={m} className="choice" htmlFor={`mode-${m}`}>
              <input type="radio" id={`mode-${m}`} name="mode" value={m} required checked={f.state.value === m} onChange={() => f.handleChange(m)} />
              <span><b>{MODE_TEXT[m].name}</b>: {MODE_TEXT[m].says}. <span className="muted">{MODE_TEXT[m].doesNot}</span></span>
            </label>
          ))}
        </form.Field>
        <AnimatePresence initial={false}>
          {mode === "PAIRED_LIVE" && (
            <motion.div key="reps" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }}
              transition={BASE} className="overflow-hidden">
              <form.Field name="replications" validators={{ onChange: ({ value }) => replicationsError(value) }}>
                {(f) => (
                  <div className="pt-1 pb-1">
                    <label htmlFor="replications">Replications</label>
                    <input id="replications" name="replications" type="number" min={1} max={10} required className="w-28"
                      value={f.state.value} onChange={(e) => f.handleChange(e.target.value)} onBlur={f.handleBlur}
                      aria-invalid={f.state.meta.errors.length > 0} aria-describedby="replications-error" />
                    <FieldError id="replications-error" errors={f.state.meta.errors} />
                  </div>
                )}
              </form.Field>
            </motion.div>
          )}
        </AnimatePresence>
      </fieldset>
      <fieldset>
        <legend>3 · Targets</legend>
        <p className="muted mb-2 text-sm">Each labelled row is one target. Leave a label empty to skip that row.</p>
        <div className="grid gap-3">
          {TARGETS.map((_, i) => (
            <div key={i} className="target-row">
              <form.Field name={`targets[${i}].label`}>
                {(f) => (
                  <div><label htmlFor={`tl${i}`}>Label {i + 1}</label>
                    <input id={`tl${i}`} maxLength={100} value={f.state.value} onChange={(e) => f.handleChange(e.target.value)} /></div>
                )}
              </form.Field>
              <form.Field name={`targets[${i}].controls`}>
                {(f) => (
                  <div><label htmlFor={`tc${i}`}>Controls {i + 1}</label>
                    <select id={`tc${i}`} value={f.state.value} onChange={(e) => f.handleChange(e.target.value as Target["controls"])}>
                      <option value="off">off</option><option value="monitor">monitor</option><option value="full">full</option>
                    </select></div>
                )}
              </form.Field>
              <form.Field name={`targets[${i}].policy`} validators={{ onBlur: ({ value }) => policyHashError(value), onSubmit: ({ value }) => policyHashError(value) }}>
                {(f) => (
                  <div className="min-w-0 flex-1"><label htmlFor={`tp${i}`}>Policy bundle hash {i + 1} (optional)</label>
                    <input id={`tp${i}`} placeholder="sha256:…" className="w-full font-mono text-[.86rem]" value={f.state.value}
                      onChange={(e) => f.handleChange(e.target.value)} onBlur={f.handleBlur}
                      aria-invalid={f.state.meta.errors.length > 0} aria-describedby={`tp${i}-error`} />
                    <FieldError id={`tp${i}-error`} errors={f.state.meta.errors} /></div>
                )}
              </form.Field>
            </div>
          ))}
        </div>
      </fieldset>
      {state.error && <p role="alert" className="refusal">{state.error}</p>}
      <button type="submit" className="primary" disabled={pending}>{pending ? "Starting…" : "Start replay"}</button>
    </form>
  );
}
