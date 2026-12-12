# Handoff: Om → Kunal · contracts 2.7.0 → 2.9.0 (OM-08) (2026-12-06)
OM-08 pre-commit verifier · §8 §9 §12 · ADR-014 ADR-016 ADR-017 · REQ-005 · replies to #87 (2026-12-02 handoff)

Three minor bumps, all on the OM-08 PR. Both owners approve (golden rule 8).

| version | change | who reads it | breaking? |
|---|---|---|---|
| 2.7.0 | `entry_type` gains `ADJUSTMENT` (the agent's ROUNDING / FX true-up; names no cause; plan D5) | ledger exports / `ns_export`, KG-06 grader if it counts entry types | Additive enum value. A consumer that switches exhaustively on `entry_type` must accept it. The factory never emits it: only the ledger writes it, on an agent action. |
| 2.8.0 | `POST /internal/v1/ns/{ns}/actions` takes `X-Policy-Decision-Id` (always) and `X-Policy-Bundle-Hash` (full only); `decision_receipt.policy_bundle_hash` is now **optional**: absent in off/monitor, where OPA isn't called (plan D6) | gateway (the route's only caller, Om), KG-06 / KG-12 receipt readers | The header is on a gateway-only internal route; the gateway sends it in this PR. A receipt **reader** must not assume `policy_bundle_hash` is present. Your fakes (KG-06 `scripted/drivers.py`, KG-08 `toolclient/fake.py`) always set it, which stays valid. |
| 2.9.0 | `decision_receipt.evidence_validation` gains `NOT_CHECKED`: off/monitor commits, where I3 doesn't run (your D7(e) choice, #87) | KG-06 grader, KG-12 audit verifier | Additive. KG-06 `grade.py:257` already counts only `full` + `VALID`, so NOT_CHECKED is "not evidence of a check" with no change needed. |

**Why minor, not major.** No field a consumer relied on was removed or renamed. `policy_bundle_hash` moved from required to optional, so a document valid under 2.6 is still valid under 2.9. The only new requirement (the header) is on a route whose sole caller is in this PR. If you'd rather call the receipt change major for the audit verifier's sake, say so in review and I'll renumber at merge.

**Also in OM-08, no contract change:** your D7(b) event types are as in your table (`ledger.adjustment_posted`, `ledger.booking_corrected`, `ledger.corporate_action_applied`, `ledger.break_classified`, `ledger.break_closed`, `ledger.break_escalated`). Events carry `transaction_id` on postings and `break_id` + `action_id` always. A break's state_version is 0 after `:load`, so the first event carries `aggregate_version` 1. Your Addendum B additions are in ADR-014.

**Known gap (as built):** CORPORATE_ACTION cash in lieu needs a price that neither the parameters nor the CA_NOTICE carry. A fractional entitlement is DOMAIN_INVALID (fail closed, an ADR-017 B6 failure). Your factory keeps holdings whole (KG-04), so B6 scenarios aren't affected. Adding a price would be a contracts minor.

Evidence: `make contracts-check` OK. Ledger tests: OM_08_* and the gateway↔ledger e2e (`OM_05_GatewayAgainstLedgerTest`: full → OPA ALLOW → real commit → receipt validates).
