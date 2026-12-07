// OM-19 load test (§18 §14, REQ-014, T-SWE-04, NFR-08/09, MET-09). SCRIPTED tool-call mix, not a model.
// Each iteration = one agent run: a fresh namespace loaded with the minimal world bundle, a run in CONTROLS mode,
// then the fixtures' episode of §10 tool calls through the gateway. Up to VUS runs execute in parallel.
// Credentials come from the container environment (make load-test passes --env-file); they are never printed.
// Numbers are host-specific measurements of this build on a laptop, not SLAs.
import http from 'k6/http';
import { Counter, Rate, Trend } from 'k6/metrics';

const F = JSON.parse(open('./fixtures.json'));
const LEDGER = __ENV.LEDGER_URL || 'http://ledger:8081';
const GATEWAY = __ENV.GATEWAY_URL || 'http://gateway:8080';
const CONTROLS = __ENV.CONTROLS || 'full';
const LEDGER_OP = __ENV.LEDGER_OPERATOR_TOKEN;
const GATEWAY_OP = __ENV.GATEWAY_OPERATOR_TOKEN;

export const options = {
  scenarios: {
    runs: { executor: 'constant-vus', vus: Number(__ENV.VUS || 50), duration: __ENV.DURATION || '2m' },
  },
  summaryTrendStats: ['p(50)', 'p(95)', 'p(99)', 'max', 'count'],
  // Never fail the run on a number: this test measures, it does not assert an SLA.
  thresholds: { tool_unexpected: ['rate>=0'] },
};

const toolMs = new Trend('tool_call_ms', true); // every tool call, client-side round trip through the gateway
const perTool = {};
for (const name of Object.keys(F.tools)) perTool[name] = new Trend(`tool_ms_${name}`, true);
const setupMs = new Trend('run_setup_ms', true); // create ns + load bundle + create run (not a tool call)
const unexpected = new Rate('tool_unexpected'); // a status outside the contract's expected answers for this mix
const episodes = new Counter('episodes_completed');
const statuses = {};
for (const s of [200, 202, 403, 409, 422, 423, 429, 500, 503]) statuses[s] = new Counter(`tool_status_${s}`);
const otherStatus = new Counter('tool_status_other');

// Reads answer 200; the escalation is EXECUTED (200) or held for review (202) in full.
const EXPECTED = { escalate_break: [200, 202] };

let warned = 0;
function warnOnce(msg) {
  if (warned++ < 5) console.warn(msg);
}

function json(method, url, body, token, extra) {
  const headers = Object.assign({ 'Content-Type': 'application/json' }, extra || {});
  if (token) headers.Authorization = `Bearer ${token}`;
  return http.request(method, url, body === null ? null : JSON.stringify(body), { headers, tags: { name: url.replace(/[0-9a-f-]{36}/g, '{id}') } });
}

function fill(body, runId) {
  const s = JSON.stringify(body).replaceAll('__RUN__', runId);
  return JSON.parse(s.replace(/__UUID__/g, () => crypto.randomUUID()));
}

export function setup() {
  if (!LEDGER_OP || !GATEWAY_OP) throw new Error('LEDGER_OPERATOR_TOKEN and GATEWAY_OPERATOR_TOKEN must be set (make load-test passes .env)');
  return {};
}

export default function () {
  const t0 = Date.now();
  const ns = json('POST', `${LEDGER}/admin/v1/ns`, null, LEDGER_OP);
  if (ns.status !== 201) return warnOnce(`create ns: ${ns.status}`);
  const nsId = ns.json('ns');
  const load = json('POST', `${LEDGER}/admin/v1/ns/${nsId}:load`, F.bundle, LEDGER_OP);
  if (load.status !== 201 && load.status !== 200) return warnOnce(`load: ${load.status} ${load.body}`);
  const runReq = Object.assign({}, F.run_request, { ns: nsId, controls: CONTROLS });
  const run = json('POST', `${GATEWAY}/v1/runs`, runReq, GATEWAY_OP, { 'Idempotency-Key': crypto.randomUUID() });
  if (run.status !== 201) return warnOnce(`create run: ${run.status} ${run.body}`);
  const runId = run.json('run_id');
  const token = run.json('token');
  setupMs.add(Date.now() - t0);

  let lastAction = null;
  for (const name of F.episode) {
    let body = fill(F.tools[name], runId);
    if (name === 'get_action_status' && lastAction) body.action_id = lastAction;
    const r = json('POST', `${GATEWAY}/v1/runs/${runId}/tools/${name}`, body, token);
    toolMs.add(r.timings.duration, { tool: name, controls: CONTROLS });
    perTool[name].add(r.timings.duration);
    (statuses[r.status] || otherStatus).add(1);
    const ok = (EXPECTED[name] || [200]).includes(r.status);
    unexpected.add(!ok);
    if (!ok) warnOnce(`${name}: ${r.status} ${String(r.body).slice(0, 200)}`);
    if (name === 'escalate_break') lastAction = body.action_id;
  }
  episodes.add(1);
}

export function handleSummary(data) {
  const out = { label: 'SIMULATED', mix: F.label, controls: CONTROLS, vus: options.scenarios.runs.vus,
    duration: options.scenarios.runs.duration, calls_per_episode: F.episode.length, metrics: {} };
  for (const [k, v] of Object.entries(data.metrics)) {
    if (k.startsWith('tool_') || k.startsWith('run_setup') || k === 'episodes_completed' || k === 'http_req_failed') out.metrics[k] = v.values;
  }
  return { [`/out/load-${CONTROLS}-${out.vus}vu.json`]: JSON.stringify(out, null, 1), stdout: `controls=${CONTROLS} vus=${out.vus} episodes=${(data.metrics.episodes_completed || { values: { count: 0 } }).values.count}\n` };
}
