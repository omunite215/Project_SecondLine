# Review console (`apps/console`)

The review console is the human-facing view of Second-Line 2.0. An LLM agent proposes actions, the gateway authorizes them, the ledger validates and commits them, and the grader scores the result. The console lets a synthetic reviewer:

- work the maker-checker approval inbox for actions the policy held as `REVIEW_REQUIRED`,
- follow a run's trace and the operations break queue,
- browse validation campaigns, metrics and replays.

The console is **never a security boundary**. The ledger's review API enforces every rule on the server side (ADR-022). The console only displays results and forwards decisions.

**Owner:** Om.

## Status

| area | status |
|---|---|
| `/login`, `/approvals`, `/approvals/[id]`, `/runs`, `/runs/[id]` (SSE trace with a 5 s polling fallback), `/breaks` (OM-21) | built; Playwright `mock` project is SIMULATED, the `live` project against a running ledger is VERIFY |
| `/validation`, `/validation/[id]`, `/lab`, `/lab/replays/[id]`, campaign export download (OM-22) | built against the eval API mock (SIMULATED) |
| Compose `ui` profile + Dockerfile (OM-23) | PLANNED |

On every page, numbers and timelines carry a provenance label (SIMULATED, SCRIPTED, REAL LLM RUN, HYPOTHETICAL or EXPLORATORY). Until the review API serves the manifest label, pages show VERIFY. Only a preregistered REAL LLM RUN counts as a result. Everything else is marked "illustrative — not a result".

## Layout

| path | what it does |
|---|---|
| `app/` | Next.js 16 App Router pages + route handlers (`app/api/…`: run events SSE, campaign export) |
| `components/` | shared UI (tables with keyboard navigation, provenance badge in `bits.tsx`, refusal states) |
| `lib/session.ts` | reviewer token in an httpOnly SameSite=Strict cookie, server-only |
| `lib/http.ts`, `lib/errors.ts` | every API call: server-only, timeouts, no redirects; unknown errors fail closed to `RETRYABLE_UNAVAILABLE` |
| `lib/jcs.ts` | RFC 8785 canonical JSON; the console server recomputes the approval digest before a decision is allowed |
| `lib/api/*.d.ts` | **generated** API types (`pnpm gen`); never hand-written |
| `tests/unit`, `tests/e2e`, `tests/mock` | vitest, Playwright, and the schema-checked review/eval mock servers |

## Run and test

Prerequisites: Node with corepack (pnpm 10). For live data you also need a ledger (`make up PROFILES="core app"`).

```bash
make test-console                 # typecheck + vitest + Playwright (mock project)
pnpm --dir apps/console dev       # http://localhost:3001
pnpm --dir apps/console gen       # regenerate lib/api types from packages/contracts
```

Environment: `SL_REVIEW_API_URL` (default `http://127.0.0.1:8081`, the ledger's review realm) and `SL_EVAL_API_URL` (default `http://127.0.0.1:8090`). To run the Playwright `live` project, set `SL_REVIEW_LIVE=1` plus the `SL_LIVE_*` variables.

## Key interfaces

- Consumes `packages/contracts/openapi/review.yaml` (ledger review realm) and `packages/contracts/openapi/eval.yaml` (eval API), with shapes in `packages/contracts/review/` and `packages/contracts/eval/`.
- Error codes come from `packages/contracts/errors.json`.
- **Truth isolation:** the console never renders truth or oracle data before grading. Eval data is shown only through the eval API, which keeps eval/blind campaigns sealed until they are analyzed.
- A held action whose digest doesn't match, or that is no longer held, can't be decided. A reason code is mandatory. `checker_id` is always the signed-in reviewer.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- [ADR-021 approvals in the ledger](../../docs/adr/ADR-021-approvals-in-ledger.md) · [ADR-022 review realm and roles](../../docs/adr/ADR-022-review-realm-and-roles.md)
- Spec §17 (console product design): `docs/spec/sections/17-console-product-design-and-demo.md`
