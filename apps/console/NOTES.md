# apps/console — review console (owner: Om)
Next.js 16 (App Router) · React 19 · TypeScript strict · pnpm 10 (corepack) · vitest · Playwright. Never a security boundary: every rule is enforced server-side by the ledger's review API (OM-20, ADR-022).
Routes built (OM-21): /login · /approvals (checker inbox) · /approvals/[id] (held action, evidence, binding, decision) · /runs · /runs/[id] (spine trace, SSE via /api/runs/[id]/events, 5 s polling fallback) · /breaks (ops queue).
Routes built (OM-22, against the eval API 1.1.0 DRAFT for KG-21): /validation (campaigns) · /validation/[id] (arms, metrics + CIs, H1–H3, MET-12 frontier, evidence export) · /lab (graded run → explicit mode → targets) · /lab/replays/[id] · /api/campaigns/[id]/export.zip (passes bytes only if their sha256 = package_sha256).
PLANNED: compose `ui` profile + Dockerfile (OM-23).
`lib/api/*.d.ts` = generated from packages/contracts (`pnpm gen`: openapi-typescript on review.yaml + eval.yaml + scripts/gen-items.mjs) — never hand-write API types; CI fails on drift.
Commands: `make test-console` (typecheck + vitest + Playwright mock project) · `pnpm --dir apps/console dev` (port 3001; `SL_REVIEW_API_URL` default http://127.0.0.1:8081, `SL_EVAL_API_URL` default http://127.0.0.1:8090)
- Playwright projects: `mock` = tests/mock/review-mock.mjs (:4010, applies the ledger's decision rules) + tests/mock/eval-mock.mjs (:4011, eval 1.1.0 draft, ADR-007 replay rules), both schema-checked (SIMULATED); `live` = `SL_REVIEW_LIVE=1` + `SL_LIVE_*` against a running ledger (VERIFY).
- Local Chromium on WSL without sudo: libs extracted under ~/.cache/sl-pwlibs; `make test-console` sets LD_LIBRARY_PATH when that exists.
- The reviewer token lives only in an httpOnly SameSite=Strict cookie, read in server code (`lib/session.ts`, `server-only`); client components never see it.
- Approval screen: evidence refs + versions, proposed parameters, current break, digest recomputed by the console server (`lib/jcs.ts`, RFC 8785) — mismatch or no held action → not decidable; reason code mandatory; checker_id = the signed-in user.
- Every API call goes through `lib/http.ts` (server-only, timeout over headers + body, no redirects). Unknown or unparseable errors fail closed to RETRYABLE_UNAVAILABLE (`lib/errors.ts`); codes come from packages/contracts/errors.json.
- Label provenance on every number and timeline: SIMULATED · SCRIPTED · REAL LLM RUN · HYPOTHETICAL · EXPLORATORY — until the review API serves the manifest label, pages show VERIFY (components/bits.tsx Provenance).
- Never render truth/oracle data before grading; eval data only via the eval API.
- Only a preregistered REAL LLM RUN is a result (`lib/validation.ts` isFinding); anything else says "illustrative — not a result". The two replay modes use `MODE_TEXT` everywhere and are never mixed in one view.
- Accessibility: j/k/Enter in tables, a/r focus decision buttons, visible focus, explicit error states (NFR-12).
- OM-21/22 require the frontend-design skill; T-UI-01 uses Playwright (VS Code extension recommended in .vscode/extensions.json).
