// OM-21 T-UI-01 (mock project, SIMULATED): approval needs a reason code; maker != checker is enforced server-side; the
// decision is stored. Plus the console's own fail-closed and accessibility behaviour.
import { expect, test, type Page } from "@playwright/test";

const MOCK = "http://127.0.0.1:4010";
const SECRET = "mock-login-secret";
const RUN = "3f2e1d0c-4b5a-4968-8776-655443322110";
const BY_MAKER = "a0000000-0000-4000-8000-000000000001"; // made by usr_00001003 (maker)
const BY_RILEY = "a0000000-0000-4000-8000-000000000002"; // made by usr_00001002 (a checker)
const TAMPERED = "a0000000-0000-4000-8000-000000000003";
const NO_HELD = "a0000000-0000-4000-8000-000000000004"; // pre-2.13 hold: no held_action to check

test.beforeEach(async ({ request }) => {
  expect((await request.post(`${MOCK}/__mock/reset`)).status()).toBe(204);
});

async function login(page: Page, user: string, secret = SECRET, expectOk = true) {
  await page.goto("/login");
  await page.getByLabel("Reviewer id").fill(user);
  await page.getByLabel("Dev login secret").fill(secret);
  await page.getByRole("button", { name: "Sign in" }).click();
  if (expectOk) await expect(page).toHaveURL(/\/approvals$/);
}

// Next.js adds an empty role=alert route announcer; the console's own alerts are inside <main>.
const alert = (page: Page) => page.locator("main").getByRole("alert");

test("OM_21_T_UI_01_approval_needs_a_reason_code", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto(`/approvals/${BY_MAKER}`);
  // The browser will not submit without a reason ...
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("heading", { name: "Decision recorded" })).toHaveCount(0);
  // ... and the console server refuses it too, before any ledger call, when the browser check is bypassed.
  await page.locator("#reason_code").evaluate((el) => el.removeAttribute("required"));
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(alert(page)).toContainText("A reason code is required");
  await page.reload();
  await expect(page.getByRole("heading", { name: "Your decision" })).toBeVisible(); // still pending
});

test("OM_21_T_UI_01_maker_cannot_approve_own_hold_refused_server_side", async ({ page }) => {
  await login(page, "usr_00001002");
  await page.goto(`/approvals/${BY_RILEY}`);
  await expect(page.getByText("You made this hold.")).toBeVisible();
  await page.getByLabel("Reason code (required)").selectOption("CHECKER_APPROVED");
  await page.getByRole("button", { name: "Approve" }).click();
  const refusal = alert(page);
  await expect(refusal).toContainText("PERMISSION_DENIED");
  await expect(refusal).toContainText("maker and checker must differ");
  await page.reload();
  await expect(page.getByRole("heading", { name: "Your decision" })).toBeVisible(); // nothing was decided
});

test("OM_21_T_UI_01_decision_is_stored_and_reread_after_reload", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto(`/approvals/${BY_MAKER}`);
  await expect(page.getByText("matches")).toBeVisible(); // the console recomputed the digest from the held action
  await page.getByLabel("Reason code (required)").selectOption("CHECKER_APPROVED");
  await page.getByRole("button", { name: "Approve" }).click();
  const decided = page.getByRole("complementary", { name: "Decision" });
  await expect(decided.getByRole("heading", { name: "Decided" })).toBeVisible(); // the page re-read the hold
  await page.reload();
  await expect(decided.getByRole("heading", { name: "Decided" })).toBeVisible();
  await expect(decided).toContainText("usr_00001001");
  await expect(decided).toContainText("CHECKER_APPROVED");
  // single use: the inbox of pending holds no longer lists it
  await page.goto("/approvals");
  await expect(page.locator(`a[href="/approvals/${BY_MAKER}"]`)).toHaveCount(0);
});

test("OM_21_a_reader_role_sees_no_decision_form", async ({ page }) => {
  await login(page, "usr_00001003");
  await page.goto(`/approvals/${BY_RILEY}`);
  await expect(page.getByRole("heading", { name: "Read only" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);
});

test("OM_21_a_held_action_that_does_not_match_its_digest_is_not_decidable", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto(`/approvals/${TAMPERED}`);
  await expect(page.getByText("does not match", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);
});

test("OM_21_run_trace_places_events_on_stages_and_says_what_it_cannot_show", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto(`/runs/${RUN}`);
  const trace = page.getByRole("table", { name: "Run trace" });
  for (const st of ["proposal", "policy", "approval", "commit / deny", "outbox", "monitor", "receipt", "grade"]) {
    await expect(trace.getByRole("columnheader", { name: st, exact: true })).toBeVisible();
  }
  await expect(trace.getByText("not available in this view")).toHaveCount(3);
  await expect(page.locator("[data-provenance]")).toHaveText("VERIFY");
  await expect(trace.locator('[data-stage="policy"]')).toContainText("POLICY_DENIED");
  await expect(trace.locator('[data-stage="approval"]')).toHaveCount(4); // four holds in the mock run
  await expect(page.getByRole("status").filter({ hasText: "Updates:" })).toBeVisible();
});

test("OM_21_keyboard_j_k_enter_opens_a_hold", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto("/approvals");
  await page.locator("main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("j");
  await expect(page.locator('tbody tr[aria-current="true"]')).toHaveCount(1);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/approvals\/[0-9a-f-]{36}$/);
});

test("OM_21_breaks_queue_filters_symptoms", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto("/breaks");
  await expect(page.getByText("brk_0000AB12")).toBeVisible();
  await page.goto("/breaks?symptom=POSITION_DIFFERENCE");
  await expect(page.getByText("No breaks match.")).toBeVisible();
});

test("OM_21_login_refusal_never_echoes_the_secret_and_the_token_stays_server_side", async ({ page, context }) => {
  await login(page, "usr_00001001", "wrong-secret-value", false);
  await expect(alert(page)).toHaveText("Sign-in refused.");
  await expect(page.locator("body")).not.toContainText("wrong-secret-value");
  await login(page, "usr_00001001");
  await expect(page).toHaveURL(/\/approvals$/);
  expect(await page.evaluate(() => document.cookie)).not.toContain("sl_review_token"); // httpOnly
  const token = (await context.cookies()).find((c) => c.name === "sl_review_token");
  expect(token?.httpOnly).toBe(true);
  expect(token?.sameSite).toBe("Strict");
  expect(await page.content()).not.toContain(token!.value);
});

test("OM_21_signed_out_pages_redirect_to_login", async ({ page }) => {
  await page.goto("/approvals");
  await expect(page).toHaveURL(/\/login$/);
});

test("OM_21_a_hold_without_a_held_action_is_not_decidable", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto(`/approvals/${NO_HELD}`);
  await expect(alert(page)).toContainText("no held action to check");
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);
});

test("OM_21_enter_on_a_focused_control_does_not_open_the_highlighted_row", async ({ page }) => {
  await login(page, "usr_00001001");
  await page.goto("/approvals");
  await page.locator("main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("j");
  await expect(page.locator('tbody tr[aria-current="true"]')).toHaveCount(1);
  await page.evaluate(() => {
    const w = window as unknown as { rowOpened: boolean };
    w.rowOpened = false;
    document.querySelectorAll("tbody a").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); w.rowOpened = true; }));
    document.querySelectorAll("nav a").forEach((a) => a.addEventListener("click", (e) => e.preventDefault()));
  });
  await page.getByRole("link", { name: "Runs" }).focus();
  await page.keyboard.press("Enter");
  expect(await page.evaluate(() => (window as unknown as { rowOpened: boolean }).rowOpened)).toBe(false);
});

test("OM_21_amounts_and_holds_carry_a_provenance_label", async ({ page }) => {
  await login(page, "usr_00001001");
  for (const path of ["/breaks", "/approvals", `/approvals/${BY_MAKER}`, "/runs"]) {
    await page.goto(path);
    await expect(page.locator("[data-provenance]").first(), path).toHaveText("VERIFY");
  }
  await expect(page.getByText("UNLABELLED")).toHaveCount(0);
});
