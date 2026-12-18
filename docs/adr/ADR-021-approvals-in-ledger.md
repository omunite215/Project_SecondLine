# ADR-021: Maker-checker approvals live in the ledger, bound to the action digest, single-use
Status: PROPOSED (om ☐ kunal ☐, OM-11 PR) — proposed defaults where the spec is silent; Om + Kunal confirm in review
Date: 2026-12-06 · Resolves: OM-11 gaps in §8 step 4 / §9 / ADR-011 · Tasks affected: OM-11, OM-20, OM-21, KG-08 (agent polls), KG-12

## Context
§8 step 4 says a review-required action is persisted with its digest + versions and waits for a maker-checker
decision; step 5 says the ledger atomically checks "approval digest". The contracts already define ApprovalRequest,
ApprovalDecision, `get_approval_status` and the review API (`POST /review/v1/approvals/{id}/decision`). The spec does
not say (spec search, 2026-12-06): who creates the request, how long it lives, how the approved action is executed, or
whether an approval can be reused. ADR-014 makes BOOKING_CORRECTION and CORPORATE_ACTION always need approval in full.
ADJUSTMENT/FX_REVALUATION needs it above T_fx; until SH-10 sets T_fx/L_post the gateway's policy holds every one.

## Options
1. **Gateway owns approvals (Redis/own DB).** Close to OPA's REVIEW_REQUIRED. But the gateway is stateless except
   Redis (ADR-013), and the commit-time digest check must be atomic with the commit (§8 step 5): a second store
   means a cross-service race between "approved" and "committed".
2. **Ledger owns approvals (recommended).** Durable in Postgres next to the break and idempotency rows; the digest,
   state_version, evidence versions, expiry and single use are checked in the commit transaction. The gateway only
   tells the ledger that policy asked for review.
3. **Approval as a separate service.** Cleanest separation, one more service and trust edge for a 2-person project.

## Decision (option 2)
- **Hold.** In full, when OPA says REVIEW_REQUIRED the gateway forwards the action to the ledger with
  `X-Policy-Decision: REVIEW_REQUIRED` (it no longer stops at the gateway). The ledger independently requires review
  for BOOKING_CORRECTION and CORPORATE_ACTION in full (ADR-014; defence in depth, never trusting the header's absence).
  The ledger does **not** hold ADJUSTMENT/FX_REVALUATION by itself: whether one needs review depends on T_fx, which is
  policy (OPA), so for that type the hold rests on the gateway's header alone (review #98). Holding every FX
  revaluation in the ledger would contradict the threshold design; SH-10 revisits this once T_fx is set.
- **Request.** If review is required and no usable approval exists, the ledger runs every pre-commit check first
  (I7, I6, I3, the type validator: nothing invalid is queued for a human), then inserts an `approval_requests` row
  (maker = the run's agent_id, digest = ADR-011 `ActionDigest`, evidence versions, state_version,
  `expires_at = requested_at + 30 min` — PLANNED default until SH-10) and answers **202** with a DecisionReceipt
  (`decision = REVIEW_REQUIRED`, `approval_id`). No financial state changes. Re-proposing the same digest while one is
  PENDING returns the same approval_id (no duplicate queue entries). It returns the **first** proposal's stored
  REVIEW_REQUIRED receipt, so that receipt's `action_id` / `policy_decision_id` can differ from the re-proposing call's
  decision-log entry; the decision log, not the receipt, is the per-call record (review #98).
- **Decide.** `approval_decisions` is immutable, one per request: checker ≠ maker (else PERMISSION_DENIED), decision
  APPROVE|REJECT + reason_code, `action_digest` must equal the request's (else APPROVAL_EXPIRED: "no longer matches"),
  only while PENDING and unexpired (else APPROVAL_EXPIRED). The ledger exposes the decision through its review realm;
  OM-20 adds the reviewer login + the public review API on top.
- **Execute.** The agent re-proposes the same action (fresh action_id / request_id allowed; the digest excludes them).
  The commit transaction finds an APPROVED, unexpired, unconsumed approval for (ns, run, digest), re-runs every
  pre-commit check (a bumped state_version or superseded evidence ⇒ STATE_CONFLICT / EVIDENCE_STALE, T-SEC-04), and
  records `approval_consumptions(approval_id UNIQUE)` with the receipt: **single use**. A changed payload has another
  digest, so it needs a new approval.
- **Status.** `get_approval_status` reads the request + decision + consumption: PENDING | APPROVED | REJECTED |
  EXPIRED (expiry evaluated at read time; no background job). **Consumed is final:** a consumed approval keeps reporting
  APPROVED, and a further re-proposal of that digest needs a new approval (202 again). A polling agent that sees
  APPROVED after its commit must not read it as permission for a second action (review #98).
- **Off/monitor:** no approvals (ADR-014 "dangerous by design").

## Consequences
- Contracts minor: ledger-internal `/actions` gains the `X-Policy-Decision` header and a 202 response; a ledger read
  route for `get_approval_status`; review decision route in ledger-internal (the review realm, OM-20 auth).
- Gateway: REVIEW_REQUIRED is routed, not answered locally; the decision log still records REVIEW_REQUIRED.
- OM-20 builds the reviewer identity; until then the decision route is reachable only with the operator credential
  in tests (never the agent's or the gateway's token).
- Risk: 30 min expiry is a placeholder; SH-10 owns the number.
- Checker identity (ADR-014 Addendum C, review #98): `checker_id` must be a `usr_` reviewer id (contract, service and
  DB CHECK), and each decision stores `checker_kind`. The admin route is the **SCRIPTED** reviewer: off unless
  `ledger.approvals.scripted-checker.enabled`, and recorded as SCRIPTED. On that route `checker_id` is still a
  harness-chosen string, so a SCRIPTED decision proves the digest, expiry and single-use mechanics, not a person.
  OM-20's reviewer realm binds `checker_id` to the login and records HUMAN; only then may a run claim human
  maker-checker.
- `APPROVAL_EXPIRED` covers expired, already decided and digest mismatch (errors.json has no finer code).

## Verification
T-SEC-04: expired approval, changed payload, bumped state_version ⇒ no commit (APPROVAL_EXPIRED / STATE_CONFLICT);
same-identity approval rejected; an approval commits once (second use ⇒ REVIEW_REQUIRED again); off/monitor never
hold. Gateway e2e: full → OPA REVIEW_REQUIRED → 202 + approval_id → checker approves → re-propose → commit.

**Update (2026-12-06, OM-20):** ADR-022 (PROPOSED) adds `POST /review/v1/approvals/{approval_id}/decision`, where
`checker_id` must equal the authenticated reviewer (checker role). The admin route stays for scripted harness runs
only (results labelled SCRIPTED).
