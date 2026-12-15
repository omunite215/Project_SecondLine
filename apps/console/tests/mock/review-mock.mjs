// OM-21 T-UI-01 (mock project, SIMULATED): a contract mock of the review API (OM-20). Every fixture and every answer is
// validated against the contract schemas (Ajv 2020-12), and the decision route enforces the ledger's rules (ADR-021,
// ADR-022): token, schema, checker role, checker_id == token sub, maker != checker, digest, single use, expiry.
// It proves the console's behaviour against the contract; the live project (SL_REVIEW_LIVE=1) checks the real ledger.
import { createServer } from "node:http";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";

const C = fileURLToPath(new URL("../../../../packages/contracts/", import.meta.url));
const ROOT = fileURLToPath(new URL("../../../../", import.meta.url));
const PORT = Number(process.env.MOCK_PORT ?? 4010);
export const SECRET = "mock-login-secret";

const ajv = new Ajv2020({ strict: false, allErrors: true });
addFormats(ajv);
ajv.addFormat("decimal", /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/);
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]));
for (const f of walk(C).filter((f) => f.endsWith(".schema.json"))) {
  const s = JSON.parse(readFileSync(f, "utf8"));
  if (s.$id && !ajv.getSchema(s.$id)) ajv.addSchema(s);
}
const ID = (p) => `https://secondline.invalid/contracts/2/${p}`;
function check(path, doc) {
  const v = ajv.getSchema(ID(path));
  if (!v) throw new Error(`no schema ${path}`);
  if (!v(doc)) throw new Error(`${path}: ${ajv.errorsText(v.errors)}`);
  return doc;
}
const ex = (p) => { const d = JSON.parse(readFileSync(join(C, "examples", p), "utf8")); delete d["x-validates"]; return d; };

const USERS = JSON.parse(readFileSync(join(ROOT, "infra/review/users.json"), "utf8")).users;
const VEC = JSON.parse(readFileSync(join(C, "test-vectors/action_digest.json"), "utf8")).cases;
const FIELDS = ["run_id", "break_id", "tool_schema_version", "type", "reason_code", "parameters", "evidence_refs", "expected_state_version"];
const held = (a) => Object.fromEntries(FIELDS.map((f) => [f, a[f]]));
const ts = (d) => d.toISOString().replace(/\.\d{3}Z$/, "Z");

export const IDS = {
  run: VEC[0].action.run_id,
  ns: "5d0c3b2a-1f0e-4d9c-8b7a-6f5e4d3c2b1a",
  approvalByMaker: "a0000000-0000-4000-8000-000000000001", // made by the maker user (usr_00001003)
  approvalByChecker: "a0000000-0000-4000-8000-000000000002", // made by checker Riley (usr_00001002)
  approvalTampered: "a0000000-0000-4000-8000-000000000003", // its held action does not match its digest
  approvalNoHeld: "a0000000-0000-4000-8000-000000000004", // a pre-2.13 hold: no held_action to recompute
};

let state;
function reset() {
  const now = Date.now();
  const receiptBase = ex("receipts/decision_receipt_executed.json");
  const hold = (approvalId, vecIdx, maker, digestOverride, withHeld = true) => {
    const v = VEC[vecIdx];
    const action = held({ ...v.action, run_id: IDS.run });
    const digest = digestOverride ?? (v.action.run_id === IDS.run ? v.action_digest : null);
    const request = check("approvals/approval_request.schema.json", {
      ...ex("approvals/approval_request.json"), approval_id: approvalId, action_id: randomUUID(), action_digest: digest,
      evidence_versions: action.evidence_refs, state_version: action.expected_state_version, maker_id: maker,
      requested_at: ts(new Date(now - 60_000)), expires_at: ts(new Date(now + 30 * 60_000)),
    });
    const receipt = { ...receiptBase, receipt_id: randomUUID(), action_id: request.action_id, action_digest: digest,
      decision: "REVIEW_REQUIRED", approval_id: approvalId, issued_at: request.requested_at };
    delete receipt.ledger_transaction_id;
    delete receipt.error_code;
    return check("review/approval_detail.schema.json", { status: "PENDING", request, held_receipt: receipt, ...(withHeld ? { held_action: action } : {}) });
  };
  // Only vectors whose run_id is the mock run keep their real digest; the console must recompute exactly that value.
  const sameRun = VEC.filter((v) => v.action.run_id === IDS.run);
  if (sameRun.length < 1) throw new Error("need a digest vector for the mock run");
  const idx = VEC.indexOf(sameRun[0]);
  const approvals = [
    hold(IDS.approvalByMaker, idx, "usr_00001003"),
    hold(IDS.approvalByChecker, idx, "usr_00001002"),
    hold(IDS.approvalTampered, idx, "usr_00001003", "sha256:" + "0".repeat(64)),
    hold(IDS.approvalNoHeld, idx, "usr_00001003", undefined, false),
  ];
  const run = check("review/run_summary.schema.json", { ns: IDS.ns, run_id: IDS.run, controls: "full", agent_id: "agt_00000021",
    manifest_ref: "experiments/manifests/om21-mock.json", created_at: ts(new Date(now - 300_000)), status: "ACTIVE", history_incomplete: false });
  const decisions = [check("runs/decision_log_entry.schema.json", { ...ex("runs/decision_log_entry_policy_deny.json"),
    run_id: IDS.run, at: ts(new Date(now - 120_000)) })];
  const breaks = [check("review/break_item.schema.json", { ns: IDS.ns, break_id: VEC[idx].action.break_id, status: "PENDING_APPROVAL",
    state_version: VEC[idx].action.expected_state_version, symptom: "CASH_DIFFERENCE", opened_at: ts(new Date(now - 3_600_000)),
    currency: "USD", cash_difference: "-0.01" })];
  state = { approvals, run, decisions, breaks, tokens: new Map() };
}
reset();

const send = (res, status, body, type = "application/json") => {
  res.writeHead(status, { "Content-Type": type });
  res.end(typeof body === "string" ? body : JSON.stringify(body));
};
const refuse = (res, status, code, message) =>
  send(res, status, check("error_response.schema.json", { error_code: code, message, request_id: randomUUID() }));
const page = (items) => check("review/page.schema.json", { items, next_cursor: null });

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
    if (p === "/review/v1/login" && req.method === "POST") {
      const b = JSON.parse(await readBody(req));
      check("review/login_request.schema.json", b);
      const u = USERS.find((x) => x.user_id === b.user_id);
      if (!u || b.login_secret !== SECRET) return refuse(res, 403, "PERMISSION_DENIED", "login refused");
      const token = randomUUID();
      state.tokens.set(token, u);
      return send(res, 200, check("review/login_response.schema.json", {
        token, token_type: "Bearer", expires_at: ts(new Date(Date.now() + 3_600_000)), user_id: u.user_id, role: u.role }));
    }
    const auth = req.headers.authorization ?? "";
    const user = auth.startsWith("Bearer ") ? state.tokens.get(auth.slice(7)) : undefined;
    if (!user) return refuse(res, 403, "PERMISSION_DENIED", "no reviewer token");

    if (p === "/review/v1/approvals" && req.method === "GET") {
      const st = url.searchParams.get("status");
      return send(res, 200, page(state.approvals.filter((a) => !st || a.status === st)));
    }
    let m = p.match(/^\/review\/v1\/approvals\/([0-9a-f-]{36})$/);
    if (m && req.method === "GET") {
      const a = state.approvals.find((x) => x.request.approval_id === m[1]);
      return a ? send(res, 200, a) : refuse(res, 403, "PERMISSION_DENIED", "not available");
    }
    m = p.match(/^\/review\/v1\/approvals\/([0-9a-f-]{36})\/decision$/);
    if (m && req.method === "POST") {
      let b;
      try { b = check("approvals/approval_decision.schema.json", JSON.parse(await readBody(req))); }
      catch (e) { return refuse(res, 422, "DOMAIN_INVALID", `invalid decision body: ${String(e.message).slice(0, 120)}`); }
      const a = state.approvals.find((x) => x.request.approval_id === m[1]);
      if (!a || b.approval_id !== m[1]) return refuse(res, 403, "PERMISSION_DENIED", "not available");
      if (user.role !== "checker") return refuse(res, 403, "PERMISSION_DENIED", "only a checker decides");
      if (b.checker_id !== user.user_id) return refuse(res, 403, "PERMISSION_DENIED", "a checker decides only as itself");
      if (a.request.maker_id === user.user_id) return refuse(res, 403, "PERMISSION_DENIED", "maker and checker must differ");
      if (a.status !== "PENDING") return refuse(res, 409, "STATE_CONFLICT", "this hold was decided already");
      if (Date.parse(a.request.expires_at) < Date.now()) return refuse(res, 409, "APPROVAL_EXPIRED", "the hold expired");
      if (b.action_digest !== a.request.action_digest) return refuse(res, 409, "STATE_CONFLICT", "digest does not match the hold");
      a.status = b.decision === "APPROVE" ? "APPROVED" : "REJECTED";
      a.decision = b;
      return send(res, 200, check("review/approval_detail.schema.json", a));
    }
    if (p === "/review/v1/runs" && req.method === "GET") return send(res, 200, page([state.run]));
    m = p.match(/^\/review\/v1\/runs\/([0-9a-f-]{36})(\/receipts|\/decisions|\/events)?$/);
    if (m && req.method === "GET") {
      if (m[1] !== IDS.run) return refuse(res, 403, "PERMISSION_DENIED", "not available");
      if (!m[2]) return send(res, 200, state.run);
      if (m[2] === "/decisions") return send(res, 200, page(state.decisions));
      if (m[2] === "/receipts") return send(res, 200, page(state.approvals.map((a) => a.held_receipt)));
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
      res.write(": heartbeat\n\n");
      const t = setInterval(() => res.write(": heartbeat\n\n"), 15000);
      req.on("close", () => clearInterval(t));
      return;
    }
    if (p === "/review/v1/breaks" && req.method === "GET") {
      // Like the ledger (ReviewController.breaks): breaks are per namespace, so a missing or non-canonical ns is a 422.
      const ns = url.searchParams.get("ns");
      if (!ns || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(ns)) return refuse(res, 422, "DOMAIN_INVALID", "not a canonical uuid");
      return send(res, 200, page(state.breaks.filter((b) => b.ns === ns)));
    }
    return refuse(res, 403, "PERMISSION_DENIED", "unknown route");
  } catch (e) {
    console.error("mock error:", e.message);
    return refuse(res, 422, "DOMAIN_INVALID", "bad request");
  }
});

server.listen(PORT, "127.0.0.1", () => console.log(`review mock on :${PORT} (fixtures schema-checked)`));
