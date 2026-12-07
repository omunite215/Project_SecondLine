// OM-21/OM-22: page items are typed `object` in review.yaml, so their item types are generated here from the same contract
// schemas (never hand-written): a throwaway OpenAPI shim whose components $ref each item schema, then openapi-typescript.
import { execFileSync } from "node:child_process";
import { writeFileSync, rmSync } from "node:fs";
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL("..", import.meta.url));
const C = "../../packages/contracts";
const items = {
  approval_detail: "review/approval_detail.schema.json",
  run_summary: "review/run_summary.schema.json",
  break_item: "review/break_item.schema.json",
  decision_receipt: "receipts/decision_receipt.schema.json",
  decision_log_entry: "runs/decision_log_entry.schema.json",
  error_response: "error_response.schema.json",
  // OM-22: eval API 1.1.0 (contracts 2.14.0)
  campaign: "eval/campaign.schema.json",
  campaign_run: "eval/campaign_run.schema.json",
  metrics_report: "eval/metrics_report.schema.json",
  replay_request: "eval/replay_request.schema.json",
  replay_job: "eval/replay_job.schema.json",
  export_status: "eval/export_status.schema.json",
};
const shim = `${here}lib/api/.items.openapi.json`;
writeFileSync(shim, JSON.stringify({
  openapi: "3.1.0", info: { title: "review page items (generated shim)", version: "1" }, paths: {},
  components: { schemas: Object.fromEntries(Object.entries(items).map(([k, p]) => [k, { $ref: `../../${C}/${p}` }])) },
}));
try {
  execFileSync("pnpm", ["exec", "openapi-typescript", shim, "-o", "lib/api/items.d.ts"], { cwd: here, stdio: "inherit" });
} finally {
  rmSync(shim);
}
