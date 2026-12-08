# Handoff: Om → Kunal · contracts 2.11.0 → 2.12.0: review API (OM-20, ADR-022 PROPOSED) (2026-12-06)

| change | consumer | kind |
|---|---|---|
| `openapi/review.yaml` 1.1.0: login, runs, run, run receipts / decisions (keyset pages), run events (SSE), breaks, approvals list/detail, checker decision | OM-21/22 console; KG-15 runner may read receipts here or keep the admin export | Additive (served by the ledger's new `/review/**` realm) |
| `review/login_request`, `review/login_response`, `review/page`, `review/approval_detail` schemas | console; codegen (py/java) | New |
| `review/run_summary`, `review/break_item` (typed page items; errors listed per route: 422, and 503 on events when > 20 streams) | console | New |
| `approval_request.evidence_versions` may be empty (an ESCALATE hold cites no evidence; the ledger already stored `[]`) | any approval_request reader | Relaxed |
| review.yaml 1.0.0's approvals list was an array, now a page | nobody implemented 1.0.0 | Shape change on an unbuilt route |

What you may need:
- **Harness decisions.** The admin-realm decision route (`POST /admin/v1/ns/{ns}/approvals/{id}/decision`, operator
  credential) still works for scripted runs. ADR-022 says its `checker_id` is a declared harness identity, so label
  results **SCRIPTED**, never human review. Since review #98 (ADR-014 Addendum C) the ledger records this itself: each
  decision stores `checker_kind` (SCRIPTED on the admin route, HUMAN on `/review/v1`), `checker_id` must be `usr_`, and
  the admin route only works with `LEDGER_APPROVALS_SCRIPTED_CHECKER_ENABLED=true` on the ledger.
- **Please confirm ADR-022** (role matrix U4: only `checker` decides, as itself; maker / validator / engineer read). It
  closes ADR-021's interim `checker_id` caveat for human review.
- **KG-15: please name manifests split-neutrally** (e.g. `mf_<opaque>`, never `eval-…` / `blind-…`). Reviewers see
  `manifest_ref` (leakage audit, low risk).
- "actions" from the card are the run's receipts (one per decision, EXECUTED / REVIEW_REQUIRED / DENY); there is no
  separate actions route.
- **No truth crosses this API.** Reviewers see ledger data only (runs, symptoms-only breaks, receipts, decision-log
  entries, hold bindings).

Tests: `OM_20_ReviewApiTest` (login, realm isolation, checker-only and as-itself, maker = checker refused, keyset pages),
`OM_20_ReviewEventsTest` (new receipt over SSE in < 1 s locally, SIMULATED; Last-Event-ID resume; 403 without a token),
`OM_20_ReviewUsersTest`.
