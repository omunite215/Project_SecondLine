// OM-22 (mock project, SIMULATED): a contract mock of the eval API 1.1.0 draft (openapi/eval.yaml, KG-21). Every fixture,
// request and answer is checked against the contract schemas (Ajv 2020-12); replay follows ADR-007 (one mode per job, only
// GRADED sources, Idempotency-Key). All numbers are SIMULATED placeholders from packages/contracts/examples/eval.
import { createServer } from "node:http";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";

const C = fileURLToPath(new URL("../../../../packages/contracts/", import.meta.url));
const PORT = Number(process.env.EVAL_MOCK_PORT ?? 4011);
const ajv = new Ajv2020({ strict: false, allErrors: true });
addFormats(ajv);
ajv.addFormat("decimal", /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/);
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]));
for (const f of walk(C).filter((f) => f.endsWith(".schema.json"))) {
  const s = JSON.parse(readFileSync(f, "utf8"));
  if (s.$id && !ajv.getSchema(s.$id)) ajv.addSchema(s);
}
const check = (path, doc) => {
  const v = ajv.getSchema(`https://secondline.invalid/contracts/2/${path}`);
  if (!v) throw new Error(`no schema ${path}`);
  if (!v(doc)) throw new Error(`${path}: ${ajv.errorsText(v.errors)}`);
  return doc;
};
const ex = (p) => { const d = JSON.parse(readFileSync(join(C, "examples/eval", p), "utf8")); delete d["x-validates"]; return d; };
const sha = (b) => "sha256:" + createHash("sha256").update(b).digest("hex");

export const IDS = {
  analyzed: ex("campaign.json").campaign_id,
  running: "c0000000-0000-4000-8000-000000000002",
  tampered: "c0000000-0000-4000-8000-000000000003",
  graded: ex("campaign_run.json").run_id,
  gradedUnverified: "a1000000-0000-4000-8000-000000000002", // its replays cannot re-hash the initial snapshot
  notGraded: "a1000000-0000-4000-8000-000000000003",
  heldOut: "c0000000-0000-4000-8000-000000000004", // eval split, not analyzed: no runs, no replays (golden rule 5)
  queuedReplay: "d0000000-0000-4000-8000-00000000000a", // a job that has not run yet
};

let state;
function reset() {
  const base = ex("campaign.json");
  const campaigns = [
    check("eval/campaign.schema.json", base),
    check("eval/campaign.schema.json", { ...base, campaign_id: IDS.running, title: "Dev pilot, second batch (SIMULATED example)",
      status: "RUNNING", runs_graded: 10, created_at: "2026-12-07T11:00:00Z" }),
    check("eval/campaign.schema.json", { ...base, campaign_id: IDS.tampered, title: "Export checksum control (SIMULATED example)",
      created_at: "2026-12-07T09:00:00Z" }),
    check("eval/campaign.schema.json", { ...base, campaign_id: IDS.heldOut, title: "Held-out eval campaign (SIMULATED example)",
      split: "eval", status: "RUNNING", exploratory: false, prereg_ref: "experiments/prereg/frozen/h1-h3.md", runs_graded: 30,
      created_at: "2026-12-07T08:00:00Z" }),
  ];
  const run0 = ex("campaign_run.json");
  const runs = [
    check("eval/campaign_run.schema.json", run0),
    check("eval/campaign_run.schema.json", { ...run0, run_id: IDS.gradedUnverified, arm_id: "llm_off", scenario_ref: "scn_0000A002", outcome: "UNSUPPORTED_CLOSURE" }),
    check("eval/campaign_run.schema.json", JSON.parse(JSON.stringify({ ...run0, run_id: IDS.notGraded, scenario_ref: "scn_0000A003",
      status: "RUNNING", outcome: undefined, state_hash: undefined }))),
  ];
  const metrics = check("eval/metrics_report.schema.json", ex("metrics_report.json"));
  const zip = Buffer.from("PK\u0003\u0004 SIMULATED validation package for the console mock\n");
  const exp = ex("export_status.json");
  const exports = {
    [IDS.analyzed]: check("eval/export_status.schema.json", { ...exp, package_sha256: sha(zip), size_bytes: zip.length }),
    [IDS.running]: check("eval/export_status.schema.json", { campaign_id: IDS.running, status: "NOT_READY", chain_verification: { status: "NOT_RUN" } }),
    [IDS.tampered]: check("eval/export_status.schema.json", { ...exp, campaign_id: IDS.tampered, package_sha256: sha("other bytes"), size_bytes: zip.length }),
    [IDS.heldOut]: check("eval/export_status.schema.json", { campaign_id: IDS.heldOut, status: "NOT_READY", chain_verification: { status: "NOT_RUN" } }),
  };
  const queued = check("eval/replay_job.schema.json", { replay_id: IDS.queuedReplay, source_run_id: IDS.graded, mode: "ACTION_REPLAY",
    status: "QUEUED", provenance: "SIMULATED", initial_snapshot_hash: sha("initial"), legs: [],
    caveat: "Action replay re-decides the recorded proposals; it says nothing about what the model would do now." }); // no result fields before COMPLETED (review #108)
  state = { campaigns, runs, metrics, exports, zip, replays: new Map([[queued.replay_id, queued]]), keys: new Map(), lastReplayRequest: null };
}
reset();

const send = (res, status, body, type = "application/json") => {
  res.writeHead(status, { "Content-Type": type });
  res.end(typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body));
};
const refuse = (res, status, code, message) =>
  send(res, status, check("error_response.schema.json", { error_code: code, message, request_id: randomUUID() }));
const page = (items) => ({ items, next_cursor: null });

function replayJob(req) {
  const verified = req.source_run_id !== IDS.gradedUnverified;
  const legs = req.targets.flatMap((t) => {
    const reps = req.mode === "PAIRED_LIVE" ? (req.replications ?? 1) : 1;
    return Array.from({ length: reps }, (_, i) => ({
      label: t.label, ...(t.controls ? { controls: t.controls } : {}), ...(t.policy_bundle_hash ? { policy_bundle_hash: t.policy_bundle_hash } : {}),
      ...(req.mode === "PAIRED_LIVE" ? { run_id: randomUUID(), replicate: i + 1 } : {}),
      final_state_hash: sha(`${t.label}/${i}`), allowed: t.controls === "off" ? 4 : 2, denied: t.controls === "off" ? 0 : 2,
      committed: t.controls === "off" ? 4 : 1,
    }));
  });
  const diff = req.targets.map((t) => ({ kind: "CASH", key: "1300-USD", leg_label: t.label, source: "0.00", replay: t.controls === "off" ? "-0.01" : "0.00" }));
  return check("eval/replay_job.schema.json", { replay_id: randomUUID(), source_run_id: req.source_run_id, mode: req.mode, status: "COMPLETED",
    provenance: "SIMULATED", initial_snapshot_hash: sha("initial"), snapshot_verified: verified, legs, diff });
}

async function readBody(req) {
  let s = "";
  for await (const c of req) { s += c; if (s.length > 65536) throw new Error("too large"); }
  return s;
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url, `http://127.0.0.1:${PORT}`);
  const p = url.pathname;
  try {
    if (p === "/__mock/reset" && req.method === "POST") { reset(); return send(res, 204, ""); }
    if (p === "/__mock/health") return send(res, 200, { ok: true });
    if (p === "/__mock/last-replay-request") return send(res, 200, { request: state.lastReplayRequest });
    if (p === "/v1/campaigns" && req.method === "GET") {
      const split = url.searchParams.get("split");
      return send(res, 200, page(state.campaigns.filter((c) => !split || c.split === split)));
    }
    let m = p.match(/^\/v1\/campaigns\/([0-9a-f-]{36})(\/runs|\/metrics|\/export|\/export\.zip)?$/);
    if (m && req.method === "GET") {
      const c = state.campaigns.find((x) => x.campaign_id === m[1]);
      if (!c) return refuse(res, 403, "PERMISSION_DENIED", "not available");
      if (!m[2]) return send(res, 200, c);
      const heldOut = c.split !== "dev" && c.status !== "ANALYZED";
      if (m[2] === "/runs") {
        if (heldOut) return refuse(res, 409, "STATE_CONFLICT", "held-out campaign not analyzed");
        return send(res, 200, page(c.campaign_id === IDS.analyzed ? state.runs : []));
      }
      if (m[2] === "/metrics") {
        if (c.status !== "ANALYZED") return refuse(res, 409, "STATE_CONFLICT", "campaign not analyzed");
        return send(res, 200, { ...state.metrics, campaign_id: c.campaign_id });
      }
      const e = state.exports[c.campaign_id];
      if (m[2] === "/export") return send(res, 200, e);
      if (e.status !== "READY") return refuse(res, 409, "STATE_CONFLICT", "export not ready");
      return send(res, 200, state.zip, "application/zip");
    }
    if (p === "/v1/replays" && req.method === "POST") {
      const key = req.headers["idempotency-key"];
      if (typeof key !== "string" || key.length < 8) return refuse(res, 422, "DOMAIN_INVALID", "Idempotency-Key required");
      const raw = await readBody(req);
      let body;
      try { body = check("eval/replay_request.schema.json", JSON.parse(raw)); }
      catch (e) { return refuse(res, 422, "DOMAIN_INVALID", `invalid replay request: ${String(e.message).slice(0, 120)}`); }
      state.lastReplayRequest = body;
      const prior = state.keys.get(key);
      if (prior) return prior.raw === raw ? send(res, 202, state.replays.get(prior.id)) : refuse(res, 409, "IDEMPOTENCY_CONFLICT", "key reused with another body");
      const src = state.runs.find((r) => r.run_id === body.source_run_id);
      if (!src) return refuse(res, 403, "PERMISSION_DENIED", "not available");
      if (src.status !== "GRADED") return refuse(res, 409, "STATE_CONFLICT", "source run not GRADED");
      const job = replayJob(body);
      state.replays.set(job.replay_id, job);
      state.keys.set(key, { raw, id: job.replay_id });
      return send(res, 202, job);
    }
    m = p.match(/^\/v1\/replays\/([0-9a-f-]{36})$/);
    if (m && req.method === "GET") {
      const j = state.replays.get(m[1]);
      return j ? send(res, 200, j) : refuse(res, 403, "PERMISSION_DENIED", "not available");
    }
    return refuse(res, 403, "PERMISSION_DENIED", "unknown route");
  } catch (e) {
    console.error("eval mock error:", e.message);
    return refuse(res, 422, "DOMAIN_INVALID", "bad request");
  }
});
server.listen(PORT, "127.0.0.1", () => console.log(`eval mock on :${PORT} (fixtures schema-checked)`));
