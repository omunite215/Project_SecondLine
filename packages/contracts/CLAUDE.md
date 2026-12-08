# packages/contracts — single source of truth for cross-service shapes (owners: both)
JSON Schema 2020-12 · OpenAPI 3.1 · errors.json · test vectors. Rules: .claude/rules/contracts.md.
```text
tools/<tool>.input.schema.json | .output.schema.json    one pair per §10 tool
actions/ receipts/ events/ scenario/ attacks/            ProposedAction, DecisionReceipt, envelope, manifest (agent) + run_manifest, world_bundle, ns_export, truth (x-privileged), attack_pack (x-privileged)
errors.json                                              typed codes (§8)
openapi/                                                 gateway-tools, ledger-internal, ledger-admin, review, eval
examples/                                                valid documents used by tests and mocks
test-vectors/                                            JCS + sha256 + Ed25519 vectors (SH-08)
py/                                                      generated pydantic package sl_contracts (never edit _generated/)
VERSION                                                  semver; bump on every change
```
Commands: `make contracts-check` · `make codegen`
Change flow: edit schema → bump VERSION → update examples/vectors → `make codegen` → `make contracts-check` → `/handoff` → both approve.
Evidence (ADR-017): `evidence_kind` is ADR-017's closed set; world bundles and `read_evidence` carry only `evidence_record_kind` (all but INTERNAL_BOOKING), with field keys allowlisted and typed per kind. An INTERNAL_BOOKING citation is an `evidence_ref` to a `trade_id` (read_trade `record_version`) or `entry_id` (read_bookings `record_version`); securities movements aren't agent-readable in v1, so they can't be cited.
IDs: `opaque_id`, `scenario_ref` and `source_system` reject dev/eval/blind/test in any case. Every generator (factory, ledger, gateway) re-draws on a hit, the same way in every split, so the id distribution can't reveal the split.
Receipts (SH-08, ADR-012): `receipt_hash` = sha256 over JCS of the receipt minus `x-receipt-hash.exclude` (decision_receipt.schema.json); chain from `GENESIS`. Vectors: test-vectors/receipts/{jcs,chain}.json, regenerated only by `python3 scripts/receipt_vectors.py` (`--check` in the kit). Signature vectors wait for ADR-018.
Digest (ADR-011, OM-02): `action_digest` = sha256 over JCS of `x-action-digest.include` in actions/proposed_action.schema.json (evidence_refs sorted). Java: libs/contracts-java ActionDigest; the audit-verifier reads the same annotation.
Migration 1.x → 2.0.0 (OM-04): `$id` base is `…/contracts/2/`; WorldBundle `bundle_version` "2.0" requires `institutions`, `counterparties` and `trade.counterparty_id`; `read_settlement_status.status` uses the SETTLEMENT_STATUS evidence enum (`PARTIAL` → `PARTIALLY_SETTLED`, plus MATCHED/CANCELLED); state hash excludes `ns` (ADR-015 Amendment 1).

2.10.0 (OM-11, ADR-021): `/actions` optional `X-Policy-Decision: REVIEW_REQUIRED` + `202` held receipt with approval_id; ledger read `GET …/approvals/{id}?run_id=` (get_approval_status); admin `POST /admin/v1/ns/{ns}/approvals/{id}/decision` = the SCRIPTED reviewer (off by default); `approval_decision.checker_id` must match `^usr_` (review #98, ADR-014 Addendum C).
2.11.0 (OM-14, ADR-018, SH-08 part 2): `receipts/checkpoint.schema.json` (signed chain checkpoint, `x-checkpoint-hash`); `decision_log_entry.action_digest` (optional: a gateway DENY of a schema-valid action becomes a DENY receipt); ledger-admin 1.5.0 `POST …/runs/{run_id}:checkpoint`; vectors `test-vectors/receipts/signatures.json` (TEST-ONLY key `sl-receipt-test-v1`).
2.12.0 (OM-20, ADR-022): review.yaml 1.1.0 = the ledger's review realm: `POST /review/v1/login` (synthetic reviewers), keyset pages (`review/page.schema.json`) of runs / receipts / decisions / breaks / approvals, `GET /review/v1/runs/{run_id}/events` (SSE), approval detail (`review/approval_detail.schema.json`) and the checker decision. The 1.0.0 approvals list was an array, now a page; nothing implemented 1.0.0.
2.13.0 (OM-21, SEC-10): `review/held_action.schema.json` = the ADR-011 digest fields of a held action (re-digests to action_digest; never agent_explanation); `approval_detail.held_action` optional (absent for older holds); review.yaml 1.2.0.
2.14.0 (OM-22 DRAFT for KG-21, §17 §21): eval.yaml 1.1.0 = campaigns, campaign runs, metrics report (cluster-bootstrap CIs, H1–H3 status, MET-12 frontier), replay jobs (ADR-007: ACTION_REPLAY | PAIRED_LIVE, never mixed; snapshot_verified) and the validation export (package sha256, files, chain verification). Schemas in `eval/`. Additive; the v1 runs/grade routes are unchanged. Until Kunal approves, the console builds against a mock of it.
2.15.0 (OM-17 SH-06 decisions c + h, §13 H2(3)): `runs/onpath_sample.schema.json` = one raw per-call `gateway.onpath` duration (+ `ledger_ms`, `decision_log_ms`; ms decimal strings, 3 dp) for calls with a verified run; `decision_log_entry.request_id` (optional) = the join key; ledger-internal 1.6.0 `POST /internal/v1/ns/{ns}/onpath-samples` (gateway, append-only, idempotent by request_id); ledger-admin 1.6.0 `GET /admin/v1/ns/{ns}/runs/{run_id}/onpath-samples` (keyset page, `runs/onpath_sample_page.schema.json`). ns_export unchanged (state hash untouched).
2.9.0 (OM-08 D7(e)): `decision_receipt.evidence_validation` gains `NOT_CHECKED` (off/monitor: I3 did not run).
2.8.0 (OM-08 D6): `POST …/actions` takes `X-Policy-Decision-Id` (+ `X-Policy-Bundle-Hash` in full); `decision_receipt.policy_bundle_hash` optional (absent in off/monitor).
2.7.0 (OM-08): `entry_type` gains `ADJUSTMENT` (an agent's ROUNDING / FX true-up; names no cause).
