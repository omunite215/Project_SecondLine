// OM-22 (mock project, SIMULATED): Validation, Evidence Export and the Counterfactual Lab against the eval API 1.1.0
// draft mock. Done criteria: provenance on every view; the Lab never conflates the two replay modes (T-EVAL-03).
import { expect, test, type Page } from "@playwright/test";

const REVIEW = "http://127.0.0.1:4010";
const EVAL = "http://127.0.0.1:4011";
const ANALYZED = "c0000000-0000-4000-8000-000000000001";
const RUNNING = "c0000000-0000-4000-8000-000000000002";
const TAMPERED = "c0000000-0000-4000-8000-000000000003";
const GRADED = "3f2e1d0c-4b5a-4968-8776-655443322110";
const UNVERIFIED = "a1000000-0000-4000-8000-000000000002";
const HELD_OUT = "c0000000-0000-4000-8000-000000000004";
const QUEUED = "d0000000-0000-4000-8000-00000000000a";

test.beforeEach(async ({ request }) => {
  expect((await request.post(`${REVIEW}/__mock/reset`)).status()).toBe(204);
  expect((await request.post(`${EVAL}/__mock/reset`)).status()).toBe(204);
});

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Reviewer id").fill("usr_00001001");
  await page.getByLabel("Dev login secret").fill("mock-login-secret");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/approvals$/);
}
const main = (page: Page) => page.locator("main");

test("OM_22_validation_lists_campaigns_with_split_and_provenance", async ({ page }) => {
  await login(page);
  await page.goto("/validation");
  const rows = main(page).locator("tbody tr");
  await expect(rows).toHaveCount(4);
  await expect(rows.first().locator("[data-provenance]")).toHaveText("SIMULATED");
  await expect(rows.first()).toContainText("dev");
});

test("OM_22_metrics_show_ci_and_provenance_on_every_row_and_simulated_is_not_a_result", async ({ page }) => {
  await login(page);
  await page.goto(`/validation/${ANALYZED}`);
  const table = page.getByRole("table", { name: "Metrics" });
  const rows = table.locator("tbody tr");
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("MET-03");
  await expect(rows.first()).toContainText("[-0.20, -0.04]");
  await expect(rows.first().locator("[data-provenance]")).toHaveText("SIMULATED");
  await expect(main(page)).toContainText("cluster bootstrap by scenario, 95%");
  const h2 = page.getByRole("region", { name: "H2" });
  await expect(h2).toContainText("not analyzed");
  await expect(h2).toContainText("illustrative — not a result");
});

test("OM_22_a_campaign_not_analyzed_shows_no_numbers", async ({ page }) => {
  await login(page);
  await page.goto(`/validation/${RUNNING}`);
  await expect(main(page)).toContainText("Not analyzed yet");
  await expect(page.getByRole("table", { name: "Metrics" })).toHaveCount(0);
  await expect(page.getByRole("img", { name: /frontier/i })).toHaveCount(0);
});

test("OM_22_MET_12_frontier_plots_each_point_with_its_axes_named", async ({ page }) => {
  await login(page);
  await page.goto(`/validation/${ANALYZED}`);
  const fig = page.getByRole("img", { name: /frontier: MET-01 coverage against MET-03 risk/i });
  await expect(fig).toBeVisible();
  await expect(fig.locator("[data-point]")).toHaveCount(1);
  await expect(page.getByRole("table", { name: "Frontier points" }).locator("tbody tr")).toHaveCount(1);
});

test("OM_22_export_shows_checksum_and_chain_status_and_the_download_matches_it", async ({ page, request }) => {
  await login(page);
  await page.goto(`/validation/${ANALYZED}`);
  const exp = page.getByRole("region", { name: "Evidence export" });
  await expect(exp).toContainText("ready");
  await expect(exp).toContainText("verified");
  await expect(exp).toContainText("checkpoint anchored");
  const want = (await (await request.get(`${EVAL}/v1/campaigns/${ANALYZED}/export`)).json()).package_sha256 as string;
  const dl = page.waitForEvent("download");
  await exp.getByRole("link", { name: "Download package" }).click();
  const file = await (await dl).path();
  const { createHash } = await import("node:crypto");
  const { readFileSync } = await import("node:fs");
  expect("sha256:" + createHash("sha256").update(readFileSync(file)).digest("hex")).toBe(want);
});

test("OM_22_the_download_proxy_refuses_a_package_whose_bytes_do_not_match_its_checksum", async ({ page }) => {
  await login(page);
  const r = await page.request.get(`/api/campaigns/${TAMPERED}/export.zip`);
  expect(r.status()).toBe(502);
  expect(await r.text()).not.toContain("PK");
});

test("OM_22_export_not_ready_offers_no_download", async ({ page }) => {
  await login(page);
  await page.goto(`/validation/${RUNNING}`);
  const exp = page.getByRole("region", { name: "Evidence export" });
  await expect(exp).toContainText("not ready");
  await expect(exp.getByRole("link", { name: "Download package" })).toHaveCount(0);
});

test("OM_22_T_EVAL_03_lab_needs_an_explicit_mode_and_action_replay_sends_one_replication", async ({ page, request }) => {
  await login(page);
  await page.goto(`/lab?campaign=${ANALYZED}`);
  await expect(page.getByRole("radio", { name: /Action replay/ })).not.toBeChecked();
  await expect(page.getByRole("radio", { name: /Paired live/ })).not.toBeChecked();
  await page.getByRole("radio", { name: new RegExp(GRADED.slice(0, 8)) }).check();
  await page.getByRole("button", { name: "Start replay" }).click();
  await expect(page).toHaveURL(/\/lab\?campaign=/); // no mode chosen: the browser does not submit
  await page.getByRole("radio", { name: /Action replay/ }).check();
  await expect(page.getByLabel("Replications")).toHaveCount(0);
  await page.getByRole("button", { name: "Start replay" }).click();
  await expect(page).toHaveURL(/\/lab\/replays\/[0-9a-f-]{36}$/);
  const sent = (await (await request.get(`${EVAL}/__mock/last-replay-request`)).json()).request;
  expect(sent.mode).toBe("ACTION_REPLAY");
  expect(sent.replications).toBe(1);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Action replay");
  await expect(main(page)).toContainText("does not show how an agent would adapt");
  await expect(main(page)).not.toContainText("Paired live");
  await expect(main(page).locator("[data-provenance]").first()).toHaveText("SIMULATED");
  await expect(page.getByRole("table", { name: "State diff" })).toBeVisible();
});

test("OM_22_paired_live_asks_for_replications_and_says_it_is_not_identical_action_causality", async ({ page }) => {
  await login(page);
  await page.goto(`/lab?campaign=${ANALYZED}`);
  await page.getByRole("radio", { name: new RegExp(GRADED.slice(0, 8)) }).check();
  await page.getByRole("radio", { name: /Paired live/ }).check();
  await page.getByLabel("Replications").fill("2");
  await page.getByRole("button", { name: "Start replay" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Paired live run");
  await expect(main(page)).toContainText("not identical-action causality");
  await expect(main(page)).not.toContainText("Action replay");
  await expect(page.getByRole("table", { name: "Legs" }).locator("tbody tr")).toHaveCount(4); // 2 targets × 2 replications
});

test("OM_22_T_EVAL_03_an_unverified_snapshot_shows_no_diff", async ({ page }) => {
  await login(page);
  await page.goto(`/lab?campaign=${ANALYZED}`);
  await page.getByRole("radio", { name: new RegExp(UNVERIFIED.slice(0, 8)) }).check();
  await page.getByRole("radio", { name: /Action replay/ }).check();
  await page.getByRole("button", { name: "Start replay" }).click();
  await expect(main(page).getByRole("alert")).toContainText("initial snapshot did not re-hash");
  await expect(page.getByRole("table", { name: "State diff" })).toHaveCount(0);
});

test("OM_22_lab_lists_only_graded_runs", async ({ page }) => {
  await login(page);
  await page.goto(`/lab?campaign=${ANALYZED}`);
  await expect(page.getByRole("radio", { name: /a1000000-0000-4000-8000-000000000003/ })).toHaveCount(0);
  await expect(page.getByRole("radio", { name: new RegExp(GRADED.slice(0, 8)) })).toHaveCount(1);
});

test("OM_22_rule_5_lab_offers_no_held_out_campaign_before_its_analysis", async ({ page }) => {
  await login(page);
  await page.goto("/lab");
  await expect(main(page).getByRole("link", { name: /Held-out eval campaign/ })).toHaveCount(0);
  await page.goto(`/lab?campaign=${HELD_OUT}`);
  await expect(main(page)).toContainText("held-out");
  await expect(page.getByRole("button", { name: "Start replay" })).toHaveCount(0);
});

test("OM_22_a_replay_that_has_not_completed_states_no_snapshot_or_diff_conclusion", async ({ page }) => {
  await login(page);
  await page.goto(`/lab/replays/${QUEUED}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("queued");
  await expect(main(page)).toContainText("No diff until the replay completes");
  await expect(main(page)).not.toContainText("did not re-hash");
  await expect(main(page)).not.toContainText("No differences");
  await expect(page.getByRole("table", { name: "State diff" })).toHaveCount(0);
});

test("OM_22_KG_20_a_replay_caveat_is_shown_when_the_job_carries_one", async ({ page }) => {
  await login(page);
  await page.goto(`/lab/replays/${QUEUED}`);
  await expect(page.getByTestId("replay-caveat")).toContainText("says nothing about what the model would do now");
});

test("OM_22_SEC_a_forged_session_cookie_reaches_no_eval_data", async ({ page, context }) => {
  // The eval API takes no token, so the console must verify the reviewer token with the ledger before calling it.
  await context.addCookies([
    { name: "sl_review_token", value: "forged-token-value", url: "http://127.0.0.1:3001", httpOnly: true, sameSite: "Strict" },
    { name: "sl_review_who", value: JSON.stringify({ userId: "usr_00001001", role: "checker" }), url: "http://127.0.0.1:3001", httpOnly: true, sameSite: "Strict" },
  ]);
  for (const path of ["/validation", `/validation/${ANALYZED}`, `/lab?campaign=${ANALYZED}`, `/lab/replays/${QUEUED}`]) {
    await page.goto(path);
    await expect(page, path).toHaveURL(/\/login/);
  }
  const r = await page.request.get(`/api/campaigns/${ANALYZED}/export.zip`);
  expect(r.status()).toBe(401);
});
