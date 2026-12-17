// SH-16 (mock project, SIMULATED): the TanStack layer. Tables sort and filter the loaded page and remember the sort and
// density across reloads (localStorage holds display choices only); the overview polls a counts-only route that needs
// a session; form checks answer before anything is sent, and the ledger still decides.
import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";

test.beforeEach(async ({ request }) => {
  expect((await request.post(`${MOCK}/__mock/reset`)).status()).toBe(204);
});

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Reviewer id").fill("usr_00001001");
  await page.getByLabel("Dev login secret").fill("mock-login-secret");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/approvals$/);
}

const firstCells = (page: Page, col: number) =>
  page.locator("tbody tr").evaluateAll((rows, c) => rows.map((r) => r.querySelectorAll("td")[c]?.textContent ?? ""), col);

test("SH_16_table_sort_toggles_aria_sort_and_persists_across_reload", async ({ page }) => {
  await login(page);
  await page.goto("/approvals?status=all");
  const header = page.getByRole("columnheader", { name: "Maker" });
  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "ascending");
  const asc = await firstCells(page, 4);
  expect(asc).toEqual([...asc].sort());
  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "descending");
  await page.reload();
  await expect(page.getByRole("columnheader", { name: "Maker" })).toHaveAttribute("aria-sort", "descending");
  const stored = await page.evaluate(() => localStorage.getItem("sl.console.prefs.v1") ?? "");
  expect(stored).toContain('"approvals"');
  expect(stored).not.toMatch(/token|usr_|secret/); // display choices only
});

test("SH_16_quick_filter_narrows_this_page_and_says_when_nothing_matches", async ({ page }) => {
  await login(page);
  await page.goto("/breaks");
  const filter = page.getByLabel("Filter rows on this page");
  await filter.fill("brk_0000AB12");
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await expect(page.getByText(/1 of \d+ match/)).toBeVisible();
  await filter.fill("no-such-break-zzz");
  await expect(page.getByText("No rows on this page match")).toBeVisible();
  await page.getByRole("button", { name: "Clear the filter" }).click();
  await expect(filter).toHaveValue("");
});

test("SH_16_density_choice_persists", async ({ page }) => {
  await login(page);
  await page.goto("/runs");
  await page.getByRole("button", { name: "Compact rows" }).click();
  await expect(page.locator("table.gb")).toHaveAttribute("data-density", "compact");
  await page.goto("/breaks");
  await expect(page.locator("table.gb")).toHaveAttribute("data-density", "compact");
});

test("SH_16_overview_route_needs_a_session_and_serves_counts_only", async ({ page, request }) => {
  expect((await request.get("/api/overview")).status()).toBe(401);
  await login(page);
  const r = await page.request.get("/api/overview");
  expect(r.status()).toBe(200);
  expect(r.headers()["cache-control"]).toContain("no-store");
  const body = await r.json();
  expect(Object.keys(body).sort()).toEqual(["halted", "held", "openBreaks", "runs"]);
  expect(JSON.stringify(body)).not.toMatch(/token|Bearer|brk_|usr_/);
});

test("SH_16_rail_shows_pending_holds", async ({ page }) => {
  await login(page);
  await page.goto("/runs");
  await expect(page.getByRole("navigation", { name: "Sections" }).getByLabel(/\d+\+? pending/)).toBeVisible();
});

test("SH_16_login_checks_fields_before_sending", async ({ page }) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Enter your reviewer id.")).toBeVisible();
  await expect(page.getByText("Enter the dev login secret.")).toBeVisible();
  await expect(page.getByLabel("Reviewer id")).toHaveAttribute("aria-invalid", "true");
  await expect(page).toHaveURL(/\/login$/);
});

test("SH_16_provenance_label_explains_itself_on_focus", async ({ page }) => {
  await login(page);
  await page.goto("/runs");
  await page.locator("[data-provenance]").first().focus();
  await expect(page.getByText(/Provenance not served by the review API yet/).first()).toBeVisible();
});

test("SH_16_overview_hydrates_without_mismatch", async ({ page }) => {
  await login(page);
  const errors: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await expect(page.getByText(/Updated \d\d:\d\d:\d\d UTC/)).toBeVisible();
  await page.waitForTimeout(500);
  expect(errors.filter((e) => /hydrat|did not match/i.test(e))).toEqual([]);
});
