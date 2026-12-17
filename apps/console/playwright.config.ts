import { defineConfig, devices } from "@playwright/test";

// OM-21 T-UI-01 + OM-22. `mock` (default, SIMULATED): the console against tests/mock/review-mock.mjs, a schema-checked contract
// mock that enforces the ledger's decision rules. `live` (SL_REVIEW_LIVE=1, VERIFY): against a running ledger.
const live = process.env.SL_REVIEW_LIVE === "1";
// SL_E2E_PORT: run the suite beside a dev server already holding 3001.
const port = process.env.SL_E2E_PORT ?? "3001";
const api = live ? (process.env.SL_REVIEW_API_URL ?? "http://127.0.0.1:8081") : "http://127.0.0.1:4010";

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: false,
  workers: 1, // one shared mock state, reset before each test
  retries: 0,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${port}`, trace: "retain-on-failure", ...devices["Desktop Chrome"] },
  projects: [
    { name: "mock", testIgnore: /live\.spec/ },
    { name: "live", testMatch: /live\.spec/ },
  ],
  webServer: [
    ...(live ? [] : [{ command: "node tests/mock/review-mock.mjs", url: "http://127.0.0.1:4010/__mock/health", reuseExistingServer: false, timeout: 20_000 }]),
    // OM-22: the eval API 1.1.0 draft mock (KG-21 shape); the live project has no eval API to call yet (VERIFY).
    ...(live ? [] : [{ command: "node tests/mock/eval-mock.mjs", url: "http://127.0.0.1:4011/__mock/health", reuseExistingServer: false, timeout: 20_000 }]),
    { command: `pnpm build && pnpm exec next start -p ${port}`, url: `http://127.0.0.1:${port}/login`, reuseExistingServer: false, timeout: 240_000,
      env: { SL_REVIEW_API_URL: api, SL_EVAL_API_URL: process.env.SL_EVAL_API_URL ?? "http://127.0.0.1:4011", NEXT_TELEMETRY_DISABLED: "1" } },
  ],
});
