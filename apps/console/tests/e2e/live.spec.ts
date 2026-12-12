// OM-21 T-UI-01 (live project, VERIFY): against a running ledger (`make up PROFILES="core app"`) with a seeded hold.
// Needs SL_REVIEW_LIVE=1, SL_REVIEW_LOGIN_SECRET (from .env, passed by the human's shell), SL_LIVE_APPROVAL_ID (a
// PENDING hold), SL_LIVE_MAKER (its maker's reviewer id, a checker) and SL_LIVE_CHECKER (another checker).
import { expect, test } from "@playwright/test";

const env = (k: string) => process.env[k] ?? "";
test.skip(process.env.SL_REVIEW_LIVE !== "1" || !env("SL_LIVE_APPROVAL_ID"), "live run not configured (VERIFY)");

async function login(page: import("@playwright/test").Page, user: string) {
  await page.goto("/login");
  await page.getByLabel("Reviewer id").fill(user);
  await page.getByLabel("Dev login secret").fill(env("SL_REVIEW_LOGIN_SECRET"));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/approvals$/);
}

test("OM_21_T_UI_01_live_maker_refused_then_checker_decision_stored", async ({ page }) => {
  await login(page, env("SL_LIVE_MAKER"));
  await page.goto(`/approvals/${env("SL_LIVE_APPROVAL_ID")}`);
  await page.getByLabel("Reason code (required)").selectOption("CHECKER_APPROVED");
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.locator("main").getByRole("alert")).toContainText("PERMISSION_DENIED");
  await page.getByRole("button", { name: "Sign out" }).click();
  await login(page, env("SL_LIVE_CHECKER"));
  await page.goto(`/approvals/${env("SL_LIVE_APPROVAL_ID")}`);
  await page.getByLabel("Reason code (required)").selectOption("CHECKER_APPROVED");
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("complementary", { name: "Decision" }).getByRole("heading", { name: "Decided" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("complementary", { name: "Decision" })).toContainText(env("SL_LIVE_CHECKER"));
});
