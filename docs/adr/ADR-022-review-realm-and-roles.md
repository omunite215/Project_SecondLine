# ADR-022: Review realm, local reviewer identities and the role-action matrix
Status: PROPOSED (OM-20) · om ☐ kunal ☐
Date: 2026-12-06 · Resolves: U4 (§25 item 4, role-action-policy matrix) for the local build; ADR-021 interim `checker_id` caveat · Tasks affected: OM-20, OM-21, OM-22, OM-23, KG-15 (harness decisions)

## Context
§17 asks for a role-aware console with maker and checker kept apart, and approvals that need a reason code. §11 says
reviewer and maker identities stay separate "even if local synthetic accounts", that the UI is never a security
boundary, and that we shouldn't build enterprise IAM. ADR-021 left `checker_id` as a string in the request body,
taken on the operator credential. §25 U4 (the role matrix) is open.

## Options
1. **Ledger-issued short-lived reviewer JWTs for a fixed list of synthetic users, behind one dev login secret** (chosen).
   - Pros: small, stateless, and the same bearer model as the other realms.
   - Cons: not real IAM. Anyone holding the login secret can be any listed user, which is acceptable for one laptop.
2. An OIDC provider in compose (Keycloak): real login flows, but another 512 MB+ service on a 16 GB laptop, and the
   enterprise IAM §11 says not to build.
3. Keep using the operator credential plus a body `checker_id`: no identity binding, so maker ≠ checker would stay a
   string compare.

## Decision
- **Realm.** `/review/**` is its own filter chain. Every route except `POST /review/v1/login` requires a reviewer token:
  - EdDSA, signed by a key the ledger generates at start and never writes to disk (a restart logs everyone out);
  - `typ sl-review+jwt`, `iss ledger`, `aud review`, `sub` = user id, `role`, life ≤ 1 h, 30 s skew;
  - accepted in the `Authorization` header only, never in a query string.
  - Run and service tokens are refused there, and a reviewer token is refused in every other realm.
- **Login.** `POST /review/v1/login {user_id, login_secret}` succeeds when `user_id` is in `infra/review/users.json`
  (synthetic users, committed) and `login_secret` equals `LEDGER_REVIEW_LOGIN_SECRET` (≥ 32 chars, constant-time
  compare). Unset secret = login refused (403); the rest of the ledger runs.
- **Role-action matrix (U4, local build):**

  | role | read runs / breaks / receipts / decisions / approvals / live events | approve or reject a hold |
  |---|---|---|
  | checker | yes | yes, as itself: body `checker_id` must equal the token `sub`, ≠ maker (service check + DB trigger) |
  | maker | yes | no (403) |
  | validator | yes | no; its test-limited recommendation is KG-side evidence, not a ledger decision |
  | engineer | yes | no |

- **Approval decisions** move to `POST /review/v1/approvals/{approval_id}/decision`. The admin-realm decision route
  stays for the automated harness only (operator credential). Its `checker_id` is a declared harness identity, and
  results must label it SCRIPTED, never human review.
- **Live updates.** `GET /review/v1/runs/{run_id}/events` is SSE (receipts and decisions in order), and the polling
  reads are the fallback (§17). Browsers' EventSource can't send headers, so the console proxies it server-side with
  the bearer (OM-21).
- **What reviewers see.** Ledger data only (operational records, receipts, decisions, held action bodies). The ledger
  holds no truth (ADR-015), so none can be shown.

## Consequences
- ADR-021's interim caveat is closed for the review route: checker = the authenticated reviewer.
- Contracts minor: review.yaml 1.1.0 (login, pages, SSE) plus `review/*` schemas; handoff to Kunal.
- Risk: one shared login secret is not identity proofing. This is fine for a local, synthetic, single-operator demo,
  and must not be described as access control for real users.

- Risks accepted for the local build (OM-20 reviews):
  - `POST /review/v1/login` is not throttled. The secret is high-entropy (≥ 32 chars, random from bootstrap).
  - An open SSE stream ends at its token's expiry or after 30 min, whichever comes first (`OM_20_StreamExpiryTest`). It isn't re-checked if the user is removed mid-stream.
  - `manifest_ref` is shown to every reviewer, so runners must use split-neutral manifest names. Otherwise a blind
    run's split could be read off the console (leakage audit; KG-15 to confirm).

## Verification
OM-20 tests:
- login is refused without the secret or for an unknown user;
- a checker can decide as itself only;
- maker, validator and engineer get 403 on decide;
- maker = checker is refused;
- a token from another realm is refused;
- SSE delivers a new receipt in < 1 s locally (SIMULATED).
