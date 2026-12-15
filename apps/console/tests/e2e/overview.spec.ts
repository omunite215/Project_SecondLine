// SH-16 (mock project, SIMULATED): the overview, the guided tour across every screen, and the breaks queue asking the
// ledger per namespace (a missing ns is the ledger's typed 422).
import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
const SHOTS = process.env.SL_SHOTS; // set to a directory to save a screenshot of every tour step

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

test("SH_16_overview_shows_the_trust_chain_and_live_counts", async ({ page }) => {
  await login(page);
  await page.goto("/");
  const chain = page.getByRole("list", { name: "Trust chain, in order" });
  for (const s of ["Agent", "Gateway", "Ledger", "Grader", "Supervisor"]) await expect(chain.getByRole("link", { name: new RegExp(`^${s}`) })).toBeVisible();
  const stats = page.locator("#tour-stats");
  await expect(stats.getByText("holds waiting for a checker")).toBeVisible();
  await expect(stats.getByText("open breaks in recent runs")).toBeVisible();
  await expect(stats.getByText("n/a")).toHaveCount(0); // every count was served, none refused
});

test("SH_16_breaks_without_a_namespace_asks_per_known_namespace_not_a_422", async ({ page }) => {
  await login(page);
  await page.goto("/breaks");
  await expect(page.locator("main").getByRole("alert")).toHaveCount(0);
  await expect(page.getByText("brk_0000AB12")).toBeVisible();
});

test("SH_16_guided_tour_visits_every_screen", async ({ page }) => {
  test.setTimeout(120_000);
  await login(page);
  await page.getByTestId("start-tour").first().click();
  const card = page.getByRole("dialog");
  await expect(card).toContainText("Step 1 of");
  const total = Number((await card.textContent())?.match(/of (\d+)/)?.[1]);
  expect(total).toBeGreaterThanOrEqual(15);
  const seen = new Set<string>();
  for (let i = 1; i <= total; i++) {
    await expect(card).toContainText(`Step ${i} of ${total}`, { timeout: 15_000 });
    seen.add(new URL(page.url()).pathname.replace(/[0-9a-f-]{36}$/, ":id"));
    if (SHOTS) { await page.waitForTimeout(900); await page.screenshot({ path: `${SHOTS}/tour-${String(i).padStart(2, "0")}.png` }); }
    await card.getByRole("button", { name: i === total ? "Finish" : "Next" }).click();
  }
  await expect(card).toHaveCount(0);
  expect([...seen].sort()).toEqual(["/", "/approvals", "/approvals/:id", "/breaks", "/lab", "/runs", "/runs/:id", "/validation"].sort());
});
