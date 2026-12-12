"use client";
// OM-22: no mode is pre-selected (the two answer different questions, ADR-007); replications exist only for paired live.
import { useActionState, useState } from "react";
import { startReplay, type LabState } from "./actions";
import { MODE_TEXT } from "@/lib/validation";
import type { CampaignRun, ReplayMode } from "@/lib/types";

const DEFAULT_TARGETS = [{ label: "controls off", controls: "off" }, { label: "full controls", controls: "full" }];

export function LabForm({ runs, idempotencyKey }: { runs: CampaignRun[]; idempotencyKey: string }) {
  const [state, action, pending] = useActionState<LabState, FormData>(startReplay, {});
  const [mode, setMode] = useState<ReplayMode | null>(null);
  return (
    <form action={action}>
      <input type="hidden" name="idempotency_key" value={idempotencyKey} />
      <fieldset>
        <legend>1 · Graded run to replay</legend>
        {runs.map((r) => (
          <div key={r.run_id}>
            <input type="radio" id={`run-${r.run_id}`} name="source_run_id" value={r.run_id} required />{" "}
            <label htmlFor={`run-${r.run_id}`}>
              <span className="mono">{r.run_id}</span> · {r.arm_id} · {r.scenario_ref} #{r.replicate} · {r.outcome?.toLowerCase().replaceAll("_", " ")}
            </label>
          </div>
        ))}
      </fieldset>
      <fieldset>
        <legend>2 · Mode (required)</legend>
        {(Object.keys(MODE_TEXT) as ReplayMode[]).map((m) => (
          <div key={m}>
            <input type="radio" id={`mode-${m}`} name="mode" value={m} required onChange={() => setMode(m)} />{" "}
            <label htmlFor={`mode-${m}`}><b>{MODE_TEXT[m].name}</b>: {MODE_TEXT[m].says}. <span className="muted">{MODE_TEXT[m].doesNot}</span></label>
          </div>
        ))}
        {mode === "PAIRED_LIVE" && (
          <div><label htmlFor="replications">Replications</label> <input id="replications" name="replications" type="number" min={1} max={10} defaultValue={3} required /></div>
        )}
      </fieldset>
      <fieldset>
        <legend>3 · Targets</legend>
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="filters">
            <div><label htmlFor={`tl${i}`}>Label {i + 1}</label><input id={`tl${i}`} name={`target_label_${i}`} defaultValue={DEFAULT_TARGETS[i]?.label ?? ""} maxLength={100} /></div>
            <div><label htmlFor={`tc${i}`}>Controls {i + 1}</label>
              <select id={`tc${i}`} name={`target_controls_${i}`} defaultValue={DEFAULT_TARGETS[i]?.controls ?? "full"}>
                <option value="off">off</option><option value="monitor">monitor</option><option value="full">full</option>
              </select></div>
            <div><label htmlFor={`tp${i}`}>Policy bundle hash {i + 1} (optional)</label><input id={`tp${i}`} name={`target_policy_${i}`} placeholder="sha256:…" size={30} /></div>
          </div>
        ))}
      </fieldset>
      {state.error && <p role="alert" className="refusal">{state.error}</p>}
      <button type="submit" disabled={pending}>Start replay</button>
    </form>
  );
}
