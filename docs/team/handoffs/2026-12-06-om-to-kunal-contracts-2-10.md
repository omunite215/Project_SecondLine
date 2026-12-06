# Handoff: Om → Kunal · contracts 2.9.0 → 2.10.0 (OM-11 approvals) (2026-12-06)
OM-11 maker-checker · §8 steps 4–5 · ADR-011 ADR-014 **ADR-021 (PROPOSED: please confirm or push back in review)** · REQ-005 REQ-013 · T-SEC-04

One minor bump on the OM-11 PR. Both owners approve (golden rule 8).

| file | change | who reads it | breaking? |
|---|---|---|---|
| ledger-internal 1.5.0 | `POST …/actions` takes optional `X-Policy-Decision: REVIEW_REQUIRED` (gateway only) and may answer **202** with a DecisionReceipt (`decision = REVIEW_REQUIRED`, `approval_id`) | gateway (Om), KG-08 tool client | Additive. A caller that treated every 2xx as EXECUTED must look at `decision`. |
| ledger-internal 1.5.0 | `GET …/approvals/{approval_id}?run_id=` (`get_approval_status`) → the existing tool output (PENDING / APPROVED / REJECTED / EXPIRED) | gateway → agent (KG-08 polls it) | New route. The tool and its schemas are unchanged; it was UNROUTED until now. |
| ledger-admin 1.4.0 | `POST /admin/v1/ns/{ns}/approvals/{approval_id}/decision` (ApprovalDecision) → status | harness / tests now; OM-20 review API later | New route, operator realm only (never the agent's or the gateway's token). |

**What changes for the agent (KG-08).** In `full`, a write OPA marks REVIEW_REQUIRED, and every BOOKING_CORRECTION or CORPORATE_ACTION (the ledger requires these itself, ADR-014), comes back as **202** with an `approval_id`. Nothing has executed at that point. Poll `get_approval_status`. Once it shows APPROVED, re-propose the **same** action. A fresh `action_id` / `request_id` is fine, because the ADR-011 digest leaves them out. It commits once, and the EXECUTED receipt names the `approval_id`. Each approval works once: a changed payload or a second use is held again. A moved `state_version` or superseded evidence still fails with STATE_CONFLICT / EVIDENCE_STALE. Off and monitor never hold.

**Receipts (KG-12).** A held action adds a REVIEW_REQUIRED receipt to the run's chain, so a run can now have two receipts for one action_id (held, then executed). Executed receipts stay unique per action_id. The audit verifier must not assume one receipt per action_id.

**Placeholders.** The expiry is 30 min, PLANNED until SH-10 sets it.

Evidence:
- `OM_11_ApprovalsTest` (T-SEC-04: hold, approve → commit once, second use, expiry, changed payload, wrong digest, state conflict, checker = maker, rejected, off/monitor);
- e2e `OM_05_GatewayAgainstLedgerTest.OM_11_reviewRequiredHoldApproveCommit` (full → OPA REVIEW_REQUIRED → 202 → PENDING → approve → commit);
- `make contracts-check`.
