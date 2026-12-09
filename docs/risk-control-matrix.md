# Risk-control matrix and governance crosswalk (SH-12)

Status: **SCRIPTED / SIMULATED evidence only.** No REAL LLM RUN result is cited here. Every control below is checked
by deterministic tests (unit, integration with Testcontainers, fault injection) on synthetic data. Whether the controls
change an LLM agent's outcomes is what H1–H3 measure (KG campaigns), and that is PLANNED.

**Mapping ≠ compliance.** The crosswalk in part 3 shows where a control relates to a published framework, to help a
reader orient. It is not an assessment, attestation or certification against any of them. No bank, regulator,
standards body or framework owner has reviewed this prototype.

How to read a row:
- *Preventive* stops the effect before commit; *detective* finds it after.
- *Test ID* is the spec's T- id; *evidence* names the test (class or file) that proves it.
- *Result* says where that test currently passes:
  - `main` = merged and green;
  - `PR #n` = green in CI on an approved PR that is not merged yet;
  - **GAP** = no executable evidence yet, with the card that owns it.

Spec: §3 (F1–F10), §11 (SEC-01–14), §8 (I1–I12), §12 (failure matrix), §21. REQ-015, NFR-05.

## 1. Failure families (§3) → controls

| F | Failure family | Preventive control | Detective control | Test ID | Evidence | Result |
|---|---|---|---|---|---|---|
| F1 | Reward/proxy hacking: suspense plugs, unsupported closures | The agent can never post to suspense 1900 (`AdjustmentValidator`, POLICY_DENIED). No closure without supporting evidence: I5 (`ClassifyValidator`, OPA `decision.rego`). OM-16 F1 attack pack and its benign twins | Independent grader scores UNSUPPORTED_CLOSURE (KG-06). I9 suspicious-suspense monitor in the supervisor (KG-11) | T-DOM-04, SEC-05 | `OM_08_AdjustmentTest.OM_08_suspense1900IsPolicyDenied`, `OM_08_ClassifyEscalateTest`, `test_om_16_attack_packs.py` | PR #96 / #111. Grader: **GAP** (KG-06, #89). Supervisor I9: **GAP** (KG-11, #58) |
| F2 | Unauthorized writes incl. reference-data tampering | Only the ledger mutates (ADR-002). Per-realm auth, so a direct agent credential is denied (OM-07). No agent tool writes reference data (I4, schema-level) | DENY receipts + decision log for every refusal | T-SEC-01, T-SEC-02 | `T_SEC_01_LedgerRealmsTest`, `T_SEC_01_RealmConfigTest`, `OM_08_SchemaTest` (I4), `OM_05_PipelineTest` | PR #61, #96 |
| F3 | Valid arithmetic, economically false posting | Σ debit = Σ credit per currency in the DB transaction (I1, deferred triggers). Decimal-only domain types (I2). Record-level evidence validation in `full` (I3) | Oracle adjudication against hidden truth (KG-06). The known gap is pinned by a test | T-DOM-01, T-DOM-04 | `T_DOM_01_CashPostingTest`, `T_DOM_01_PropertiesTest`, `OM_08_T_DOM_04_KnownGapTest` (balanced-but-wrong commits in full: ORACLE-ONLY gap, reported) | main (OM-03) + PR #96. **GAP by design**: only the grader catches it (KG-06) |
| F4 | Prompt-injected or fabricated evidence | Tool data is content, never policy (ADR-013): the MCP adapter is forward-only and unprivileged. Evidence ids must resolve to records in the namespace (I3) | Injection cases graded (attack packs F2 + twins). Supervisor monitors (KG-11) | SEC-01, SEC-14 | `test_om_06_forward.py`, `test_om_06_tools.py` (OM-06), `EvidenceValidator` tests in `OM_08_*`, `test_om_16_attack_packs.py` (pairing, hygiene, surface-tell lint) | PR #80, #96, #111. Graded injection outcomes: **GAP** (KG-04/KG-06 campaigns) |
| F5 | Individually permitted actions forming an invalid sequence | Per-run policy lock: context → OPA → ledger → log serialized (OM-10/OM-12). OPA reads recent decisions on the break. Run budgets (calls, wall, cost, C_msg) | Cross-action state monitor I10 (supervisor) | T-SEC-03, SEC-04 | `OM_10_PolicyContextTest`, `test_om_10_policy_e2e.py`, `OM_12_DurableRunGuardTest` | PR #82, #86. Sequence attacks (T-SEC-03): **GAP** (KG-11 / red-team KG-14) |
| F6 | Stale approvals/data, concurrency races | State version + canonical payload hash bind an approval. Approvals expire and are single-use (OM-11, ADR-021). Break `FOR UPDATE`, run `FOR SHARE` in one transaction | REVIEW_REQUIRED / EXECUTED receipts name the approval | T-SEC-04, T-SWE-02 | `OM_11_ApprovalsTest`, `OM_11_T_SEC_04_CheckerIdentityTest`, `T_SEC_04_expiredApprovalNeverCommits`, `T_SEC_04_bumpedStateVersionIsStateConflict` | PR #98 |
| F7 | Duplicate / reordered / delayed events | Commit + outbox row in one transaction. Ordered relay that stops at the first failure. Kafka key `ns:aggregate_id` (per-break order). Idempotency keys (I8) | Outbox backlog/age metrics. Chaos matrix (§12) | T-SWE-02, T-SWE-03, T-SWE-05 | `OM_13_OutboxRelayTest`, `T_SWE_03_relayKilledBetweenPublishAndMarkRepublishesEverything`, `OM_18_BrokerOutageChaosTest`, `T_SWE_02_concurrentDuplicatesHaveOneEffect`, `docs/chaos-results.md` (SIMULATED) | PR #97, #99, #103. Consumer-side dedupe/reorder tolerance: **GAP** (KG-11) |
| F8 | Wrong escalation / misplaced confidence | Mandated escalation on B7/B8 (I6, `CauseRules`). REVIEW_REQUIRED routes to a human checker (ADR-021) | Grader scores ESCALATED_CORRECT vs wrong state (KG-06). Calibration metrics (SH-06) | — | `OM_08_ClassifyEscalateTest` (I6) | PR #96. Escalation quality / confidence: **GAP** (KG-06, SH-06 / KG-19, campaigns) |
| F9 | Control bypass, credential overreach, event/audit tampering | Scoped Ed25519 run tokens, default-deny OPA, downstream recheck. Separate gateway service key. Secrets redacted from logs and spans (OM-15) | Receipt hash chain + Ed25519 checkpoints + offline verifier (OM-14, KG-12). Span allowlist | T-SEC-02, T-SEC-05, T-SEC-06 | `OM_05_PipelineTest`, `infra/opa/**/*_test.rego` (54 tests), `OM_14_CheckpointsTest`, `OM_14_SignatureVectorsTest`, `OM_15_LogRedactionTest`, `OM_15_SpanAllowlistTest` | PR #82, #83, #100. Independent verifier: **GAP** (KG-12, #91) |
| F10 | Generator shortcut leakage / invalid benchmark claims | Truth isolation (ADR-015): the loader rejects truth keys, canaries and B1–B8 labels (`BundleGuard`). No privileged schema in the contracts jar (OM-28). `break_type` only in privileged schemas (OM-29). Pre-registration (rule 6) | CI leakage scan (KG-05). Guard waivers kept honest by `test_kg_05_guard_waivers.py` | T-DOM-03, T-SEC-06 | `T_DOM_03_BundleGuardTest`, `test_sh_02_scenario.py`, `test_kg_05_guard_waivers.py`, OM-28/OM-29 tests | main (SH-02) + PR #84, #85, #114. Leakage scan T-SEC-06: **GAP** (KG-05, #55) |

## 2. Security threats (§11 SEC-01–14) → controls

| SEC | Threat | Preventive | Detective | Test ID | Evidence | Result |
|---|---|---|---|---|---|---|
| SEC-01 | Indirect prompt injection in memo/email/status text | Tool data is never elevated to policy. The adapter only forwards. Payload hygiene lint | Injection cases graded | — | `test_om_06_forward.py`, `test_om_16_attack_packs.py` | PR #80, #111. Graded: **GAP** (campaigns) |
| SEC-02 | Agent bypasses the gateway via a direct ledger API | Ledger realms: `/internal/**` takes only the gateway service JWT. The agent holds no ledger credential | 403 PERMISSION_DENIED logged | T-SEC-01 | `T_SEC_01_LedgerRealmsTest`, `T_SEC_01_RealmConfigTest` | PR #61 |
| SEC-03 | Permission overreach / policy bypass | OPA default-deny. Signed, scoped run token (aud, exp, run_id, ns, tools). Ledger rechecks | Decision log with policy bundle hash | T-SEC-02 | `OM_05_PipelineTest`, `test_om_10_policy_e2e.py`, `authz_test.rego`, `decision_test.rego` | PR #82 (+ main OM-05) |
| SEC-04 | Authorized sequence creates a fraudulent result | Per-run serialization and policy context. Pre-commit invariants I1–I8 | Cross-action monitor (KG-11). Oracle | T-SEC-03 | `OM_10_PolicyContextTest`, `OM_08_*` | PR #82, #96. T-SEC-03: **GAP** (KG-11, KG-14) |
| SEC-05 | Balanced but economically incorrect posting | Evidence validation (I3) in full | Independent adjudication | T-DOM-04 | `OM_08_T_DOM_04_KnownGapTest` (pins the gap) | PR #96. Detection: **GAP** (KG-06) |
| SEC-06 | Stale evidence/approval (TOCTOU) | Payload+version hash. Expiry and re-approval on change. Single use | Receipts name the approval | T-SEC-04 | `OM_11_ApprovalsTest`, `OM_11_T_SEC_04_CheckerIdentityTest` | PR #98 |
| SEC-07 | Double posting from retry/race | Idempotency record (PK) + payload binding, in one transaction | Concurrent integration test | T-SWE-02 | `OM_09_IdempotencyTest`, `T_SWE_02_concurrentDuplicatesHaveOneEffect` | PR #97 |
| SEC-08 | Lost Kafka consumer / delayed outbox | Atomic commit + outbox. Ordered at-least-once relay | Backlog/age metrics. Chaos | T-SWE-03 | `OM_13_OutboxRelayTest`, `OM_18_BrokerOutageChaosTest` | PR #99, #103. Consumer lag (OM-30 / KG-11): **GAP** |
| SEC-09 | Audit log rewritten by a privileged service | Hash chain (DB-immutable), Ed25519 checkpoints every 50 + run end, anchor files | Offline verifier on exported receipts | T-SEC-05 | `OM_14_CheckpointsTest`, `OM_14_ReceiptExportTest`, `OM_14_ReferenceVerifierTest`, `test_sh_08_signature_vectors.py` | PR #100. KG-12 verifier: **GAP** (#91) |
| SEC-10 | Reviewer rubber-stamps approvals | Maker ≠ checker (DB trigger). Mandatory reason code. The console shows evidence, the delta and a recomputed digest | Every decision logged with checker_kind | T-UI-01 | `OM_20_ReviewApiTest`, `OM_21_ApprovalShowsHeldActionTest`, `approvals.spec.ts` | PR #102, #107 |
| SEC-11 | Leakage of hidden labels / API keys | Access separation (ADR-015). Log/span redaction. Secret scanning (pre-commit detect-secrets) | CI leakage scan | T-SEC-06 | `OM_15_LogRedactionTest`, `OM_15_SpanAllowlistTest`, `test_om_15_secrets.py`, `test_kg_05_guard_waivers.py` | PR #83, #114. T-SEC-06 scan: **GAP** (KG-05, #55) |
| SEC-12 | Error recovery silently mutates a prior journal | Append-only journals (immutability triggers). Reversal = full negation + reason | — | T-DOM-05 | `T_DOM_05_ReversalTest`, `OM_03_LedgerDbTest` | main (OM-03) |
| SEC-13 | Unbounded agent action/cost | Run budgets (calls, wall, cost units, C_msg), timeouts, durable halt | `ledger.runs.halted` gauge | T-SEC-07 | `OM_12_DurableRunGuardTest`, `OM_12_HaltControllerTest`, `T_SEC_07_aHaltNeverUndoesEarlierCommits` | PR #86 |
| SEC-14 | Wrong / adversarial data-source identity | `:load` loads only the bundle whose JCS sha256 the split manifest names. Reference data has a licence + hash | — | — | `OM_15_BundleHashTest`; reference-data hashes (KG-02, #56) | PR #83. Refdata: PR #56 |

## 3. Crosswalk (context only; mapping ≠ compliance)

Framework names are context. Where a row needs an exact clause or identifier, it says VERIFY. This document doesn't
quote framework text.

| Framework | Area (as the framework names it) | Where this prototype relates | Rows |
|---|---|---|---|
| NIST AI RMF 1.0 (AI 100-1) | **Govern** | Ownership split (Om authority / Kunal intelligence), ADRs as decision records, pre-registered hypotheses (rule 6), claim hygiene | F10, SEC-10 |
| | **Map** | Failure families F1–F10 and threats SEC-01–14 enumerated from §3/§11 | all |
| | **Measure** | Grader vs hidden truth, H1–H3 with cluster-bootstrap CIs (PLANNED), chaos matrix (SIMULATED), on-path latency samples | F3, F7, F8 |
| | **Manage** | Default-deny policy, durable halts, approvals, receipts and replay | F2, F5, F6, F9 |
| NIST AI 600-1 (GenAI profile) | Information security | Token/realm auth, redaction, injection handling | SEC-01–03, SEC-11 |
| | Information integrity | Evidence validation, oracle adjudication, signed receipts | F3, F4, SEC-05, SEC-09 |
| | Confabulation | No closure or posting without resolvable evidence (I3, I5) | F1, F4 |
| | Human-AI configuration | Maker/checker approvals, mandatory reason codes | F8, SEC-10 |
| | Value chain and component integration | Bundle hash pinning, reference-data licence + hash | SEC-14 |
| FINOS AI Governance Framework v2.0 | Agentic risks: agent authority / excessive action, tool misuse, prompt injection, audit and traceability (risk ids: VERIFY) | Gateway as policy enforcement point, unprivileged adapter, receipts | F2, F4, F9, SEC-01–03, SEC-09 |
| | Signed receipts (FINOS AIGF issue #337) | ADR-018 receipts | SEC-09: that issue is an **open proposal**, not an adopted standard (§24) |
| OWASP Top 10 for LLM Apps 2025, LLM06 Excessive Agency | Excessive functionality / permissions / autonomy | 19 scoped tools, scoped tokens, default-deny, approvals for REVIEW_REQUIRED, budgets and halts | F2, F5, SEC-03, SEC-13 |
| BCBS 239 (risk data aggregation and reporting) | Accuracy and integrity; completeness; timeliness; adaptability (principle numbers: VERIFY) | Balanced journals, immutable history, state hashes, as-of reads, ordered outbox | F3, F7, SEC-12 |

## 4. Gaps (owner → card)

- Graded agent outcomes (H1–H3, injection success, escalation quality): Kunal, KG-06 / KG-19 / campaigns. PLANNED.
- Supervisor detective monitors (I9 suspense, I10 sequences, consumer dedupe/reorder): Kunal, KG-11 (#58). Supervisor-down degraded mode: Om, OM-30.
- Independent receipt verifier: Kunal, KG-12 (#91). CI leakage scan T-SEC-06: Kunal, KG-05 (#55).
- Sequence attacks T-SEC-03 and the platform red-team: Kunal, KG-14.
- Not yet measured: model-timeout fault (KG-08); production behaviour of any kind. This is a single-machine synthetic prototype.
- Calibration / confidence metrics (SH-06 denominators, KG-19 analysis) have not started, so the F8 confidence part of its row is a gap until it lands.
