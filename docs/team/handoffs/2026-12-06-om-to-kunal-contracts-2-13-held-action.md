# Handoff: contracts 2.12.0 → 2.13.0 (OM-21, SEC-10). Om → Kunal

**What:** `review/held_action.schema.json` (new); `review/approval_detail.held_action` (optional); review.yaml 1.2.0.
**Why:** the review API showed the checker only a held action's binding (digest, evidence versions, state version),
so a checker approved a digest it could not read. The ledger now stores, at hold time, exactly the ADR-011 digest
fields of the action (V013 `approval_requests.held_action`), and serves them only if they re-digest to `action_digest`.
**Not included:** `agent_explanation` (untrusted narrative, C6). It is never stored or shown to the checker.
**Additive:** minor bump. Holds made before 2.13.0 have no `held_action`.
**Impact on your side:** none required. The audit verifier may re-digest `held_action` against the held receipt's
`action_digest` as an extra check (optional).
**Evidence:** `OM_21_ApprovalShowsHeldActionTest`; `make contracts-check` OK.
**Approve:** om ☐ kunal ☐
