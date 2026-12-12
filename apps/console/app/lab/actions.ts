"use server";
// OM-22 T-EVAL-03: start one replay. The mode is required and exactly one of ADR-007's two; ACTION_REPLAY always sends
// replications 1. The Idempotency-Key comes from the rendered form, so a double submit is the same request.
import { redirect } from "next/navigation";
import { evalApi } from "@/lib/eval";
import { requireVerifiedSession } from "@/lib/verify";
import type { ReplayMode, ReplayRequest } from "@/lib/types";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const HASH = /^sha256:[0-9a-f]{64}$/;
const CONTROLS = ["off", "monitor", "full"] as const;
const MODES: ReplayMode[] = ["ACTION_REPLAY", "PAIRED_LIVE"];

export type LabState = { error?: string };

export async function startReplay(_: LabState, f: FormData): Promise<LabState> {
  await requireVerifiedSession();
  const source = String(f.get("source_run_id") ?? "");
  const mode = String(f.get("mode") ?? "") as ReplayMode;
  const key = String(f.get("idempotency_key") ?? "");
  if (!UUID.test(source)) return { error: "Choose a graded run to replay." };
  if (!MODES.includes(mode)) return { error: "Choose a replay mode: action replay or paired live run." };
  if (!UUID.test(key)) return { error: "The form expired; reload the page." };
  const targets: ReplayRequest["targets"] = [];
  for (let i = 0; i < 4; i++) {
    const label = String(f.get(`target_label_${i}`) ?? "").trim();
    if (!label) continue;
    const controls = String(f.get(`target_controls_${i}`) ?? "");
    const hash = String(f.get(`target_policy_${i}`) ?? "").trim();
    if (!CONTROLS.includes(controls as (typeof CONTROLS)[number])) return { error: `Target ${i + 1}: choose its controls.` };
    if (hash && !HASH.test(hash)) return { error: `Target ${i + 1}: a policy bundle hash is sha256:<64 hex>.` };
    targets.push({ label: label.slice(0, 100), controls: controls as (typeof CONTROLS)[number], ...(hash ? { policy_bundle_hash: hash } : {}) });
  }
  if (targets.length === 0) return { error: "Add at least one target." };
  let replications = 1;
  if (mode === "PAIRED_LIVE") {
    replications = Number(f.get("replications") ?? "");
    if (!Number.isInteger(replications) || replications < 1 || replications > 10) return { error: "Replications: a whole number from 1 to 10." };
  }
  const r = await evalApi.createReplay({ source_run_id: source, mode, targets, replications }, key);
  if (!r.ok) return { error: `${r.refusal.error_code}: ${r.refusal.message}` };
  redirect(`/lab/replays/${r.value.replay_id}`);
}
