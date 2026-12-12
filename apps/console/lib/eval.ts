import "server-only";
// OM-22: the console's only way to the eval API (openapi/eval.yaml 1.1.0, KG-21). Graded outcomes only, after grading
// (ADR-015). The draft API has no auth yet (handoff Q4): pages still need a reviewer session, the call carries no token.
import { makeCall, q } from "./http";
import type { Campaign, CampaignRun, ExportStatus, MetricsReport, Page, ReplayJob, ReplayRequest } from "./types";

export const EVAL_BASE = process.env.SL_EVAL_API_URL ?? "http://127.0.0.1:8090";
const call = makeCall(EVAL_BASE);
const id = encodeURIComponent;

export const evalApi = {
  campaigns: (p: { cursor?: string; split?: string } = {}) => call<Page<Campaign>>("GET", `/v1/campaigns${q(p)}`, null),
  campaign: (c: string) => call<Campaign>("GET", `/v1/campaigns/${id(c)}`, null),
  runs: (c: string, p: { cursor?: string; arm_id?: string } = {}) => call<Page<CampaignRun>>("GET", `/v1/campaigns/${id(c)}/runs${q(p)}`, null),
  metrics: (c: string) => call<MetricsReport>("GET", `/v1/campaigns/${id(c)}/metrics`, null),
  exportStatus: (c: string) => call<ExportStatus>("GET", `/v1/campaigns/${id(c)}/export`, null),
  createReplay: (body: ReplayRequest, key: string) => call<ReplayJob>("POST", "/v1/replays", null, body, { "Idempotency-Key": key }),
  replay: (r: string) => call<ReplayJob>("GET", `/v1/replays/${id(r)}`, null),
};
