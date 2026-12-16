# Om Patel — board (Authority & Platform)

Owner key `om`. Claude reads this through `python3 scripts/board.py next` (prints only the cards it needs) — keep the card format exact.
**Role:** CI/CD owner — approves and merges every PR (`/review-pr <n>`); holds the Explorer HPC account (SH-19).
**Scope:** everything that AUTHORIZES, VALIDATES, COMMITS and RECORDS — ledger, gateway, MCP adapter (tool surface), OPA, budgets/halts, outbox→Kafka, receipts, secrets hygiene, observability, chaos/load, review API, console, demo env, plus agent-facing attack packs (you attack Kunal's agent; Kunal red-teams your controls).
**Machine:** ASUS Vivobook Pro 15 OLED — Ryzen 7 5800H (8C/16T), 16 GB RAM, RTX 3050 Laptop (4 GB VRAM). Work inside WSL2 (`docs/setup/OM-windows-wsl.md`). Give WSL ≤10 GB, start compose profiles selectively, JVMs at -Xmx512m. GPU = ≤4B smoke-test models only, never an experiment arm.
**Legend:** `meta` = priority | milestone | estimate (focused days, no AI assist) | `mcs` in minimum credible scope (`mcs=Xd` reduced) | `learn` interview-critical | `skills:` task skills the card requires (gate-checked) | deps (needed to START; integration lives in `done`) | status.

## M-0 Contracts & setup

### OM-01 · Monorepo bootstrap, Compose base, CI skeleton
- meta: P0 | M-0 | 2d | mcs | deps: SH-01 | status: done
- refs: §7 §19 §21 | NFR-11 NFR-06 | T-DOC-01 | ADR-009 ADR-010 | RSK-12
- build: dirs from the CLAUDE.md repo map. Gradle Kotlin DSL multi-project (services/ledger, services/gateway, libs/contracts-java) + gradle/libs.versions.toml: Java 21, Spring Boot 3.5.x pinned (4.0.x only via ADR; default chosen for Jackson-2 library compatibility). infra/compose/docker-compose.yml profiles: core (postgres 17, redis 7, opa 1.x) · app (ledger, gateway, mcp-adapter) · events (kafka KRaft, supervisor) · obs (otel-collector, jaeger, prometheus, grafana) · ui (console) · chaos (toxiproxy); healthchecks; mem_limit per service sized for a 16 GB host; multi-stage Dockerfiles so the teammate needs no JDK; multi-arch base images (Kunal is arm64). infra/db/init/00-roles.sql: schemas ledger, audit, eval; roles ledger_app, grader_ro, operator. Replace Makefile TODO stubs: bootstrap up down ps logs reset db-shell lint test codegen. GitHub Actions: path-filtered java / python / policy / console jobs next to kit-checks; Testcontainers-ready. pre-commit: gitleaks, LF, EOF. No Kubernetes.
- done: fresh clone on BOTH machines: `make bootstrap && make up PROFILES="core"` healthy in < 2 min; CI green; `make ctx` under budget; infra/CLAUDE.md lists the real commands.
- evidence: merged #9 (2026-10-29); V1 fresh clone Om 8.4 s, V2 Kunal arm64 8.4 s + 11/11 DB-role tests, V3 docs-only PR #13 merged with java/stack skipped under the required checks; CI run 40812113039 green

### OM-25 · CI/CD ownership: rulesets, required checks, PR automation
- meta: P0 | M-0 | 2d | mcs=1d | deps: SH-01 | status: doing
- refs: §19 §21 §23 | NFR-07 NFR-11 | T-DOC-01 | ADR-010 | RSK-01 RSK-14
- build: on omunite215/Project_SecondLine per docs/setup/GITHUB.md: Kunal as collaborator (Write); squash-only merges + auto-delete branches; ruleset on main (PR + 1 approval + code-owner review + conversation resolution + required checks; no force-push/deletion; no bypass on `main` — Om's own PRs need Kunal's approval; ruleset `merge-gate` lets only Om merge; immutable `m*` gate tags; settings as code in .github/settings.json + `make gh-check`); `ai-review` label + .github/workflows/claude-review.yml with secret CLAUDE_CODE_OAUTH_TOKEN; required checks grow as services land (java, python, policy, console, leakage, contracts drift); CI caches (Gradle, uv, pnpm); Dependabot entries per ecosystem; tag each milestone gate (m0…m5); review every PR within 24 h with /review-pr.
- done: a test PR from Kunal cannot merge until CI is green and Om approves; Om's own PR cannot merge without Kunal's approval + green CI and Kunal cannot merge any PR; claude-review posts on a labeled PR; GITHUB.md matches the real settings.
- evidence: 2026-12-14 `make gh-check` OK after `scripts/gh_settings.py apply --yes` (the live `main` ruleset had drifted to 5 required checks; now all 9: kit changes lint java stack python policy leakage console, strict), matching .github/settings.json and docs/setup/GITHUB.md. Merge rules observed in use: Om's PRs merge only after Kunal's approval + green CI (#187, #189), Kunal's only after Om's (#172), and only via Om's `--admin` past merge-gate. REMAINING: re-verify claude-review posts on an `ai-review`-labeled PR.

### OM-26 · Kit hardening: hpc.sh input, leakage hook, skills gate
- meta: P1 | M-0 | 0.5d | deps: SH-01 | status: done
- refs: §11 §19 §21
- skills: insecure-defaults
- build: from the SH-01 automated security review. (1) scripts/hpc.sh: reject non-numeric `TAIL` and job ids before they reach the remote command. (2) .claude/hooks/guard_edit.py: scan `new_string` in every `tool_input.edits[]` entry; block unrecognised edit shapes; anchor the test-path exemption to real test dirs/suffixes. (3) scripts/skills.py BASH_OK: reject newlines, `$(`, backticks, redirects and `&` (or shlex-parse against an exact allowlist). (4) scripts/skills.py EDIT_ALLOW: drop .claude/ and tooling/ (the guardrails), and add `Edit(...)` ask rules for them in .claude/settings.json (ask, not deny: the human approves each guardrail edit, Claude can still maintain the kit). (5) PR #1 review: cut cards don't cover spec IDs; `summary --write` and `set` fail loudly instead of no-op success; plugins must come from the manifest's marketplace; unpinned vendored skills and corrupt locks are RED; `skills.py install` needs approval (narrowed `python3 scripts/*` allow + skills' allowed-tools); `make trace-check` in kit-check (CI parity); claude-review runs on `pull_request_target`, only when Om labels, with the token as a `claude-review` environment secret limited to `main` (env required-reviewers need Enterprise on private repos; branch policies don't). Suites (tests/security, tests/kit) run in `make kit-check` and CI.
- done: one failing-first test per item under tests/security/ (OM_26_*): TAIL injection rejected; multi-edit truth wiring blocked; each bypass string rejected by the RED gate; gate-RED edits to settings/hooks/manifest blocked; `make kit-check` green.
- evidence: merged via PR #2 → PR #1 (8e42126); tests/security/test_om_26_kit_hardening.py; make kit-check green on main 2026-10-28

### OM-27 · Submission rubric check (code organization, docs, quality, completeness, deployment)
- meta: P1 | M-0 | 0.5d | deps: SH-01 | status: done
- refs: §19 §21 §23 | NFR-11 | T-DOC-01
- build: scripts/submission_check.py + `make submission-check [DEPLOY=1 REF=<branch>]`: one or more executable checks per rubric criterion (organization 20 · technical documentation 20 · code quality 15 · completeness 20 · deployment & reproducibility 25), each PASS/FAIL with evidence; DEPLOY=1 clones REF into a temp dir and runs bootstrap → up core → tests → down. Report lists failing checks and an evidence-based band per criterion (an estimate, not a grade).
- done: tests/kit/test_om_27_submission_check.py (stdlib, temp trees) green; report run on main and on the OM-01 branch, findings filed as follow-ups.
- evidence: merged #18 (2026-10-29); make submission-check + DEPLOY=1 R2 PASS; README rewrite; docs/ai move with ctx_budget following @imports

## M-1 Truthful simulator (ledger side)

### OM-02 · Java contracts library (types, schema validation, JCS, digests)
- meta: P0 | M-1 | 1d | mcs | deps: SH-02 | status: done
- refs: §9 | ADR-005 ADR-011 | REQ-005
- build: libs/contracts-java: types generated from packages/contracts (jsonschema2pojo task) or records + a generator check; networknt JSON-Schema validator with cached schemas; ErrorCode enum generated from errors.json; CanonicalJson (RFC 8785 / JCS) + Digests.sha256; ActionDigest(action, evidence versions, state_version) shared by approvals and idempotency.
- done: every §9 example validates; JCS matches SH-08 vectors once they exist; `make codegen` deterministic (CI fails on diff).
- evidence: PR (this); 36 JUnit OM_02_* in libs/contracts-java (every §9 example validates + every examples/invalid rejected, same x-validates as contracts_check); 10 kit test_OM_02_* (codegen deterministic + committed current; x-action-digest guard; golden action_digest vectors recomputed in Python); JCS vs SH-08 vectors: VERIFY when SH-08 lands; make contracts-check OK; make kit-check OK; ./gradlew test green

### OM-03 · Ledger core: schema, journal, positions, immutability
- meta: P0 | M-1 | 4d | mcs | deps: OM-01, OM-02, SH-03 | status: done
- refs: §5 §9 | REQ-002 | T-DOM-01 T-DOM-05 | I1 I2 | ADR-002 | NFR-02 | SEC-12
- build: Flyway V001+: institutions, counterparties, instruments, trades, bookings, allocations, settlement_instructions, settlement_events, custodian_records, positions (projection), cash_accounts, journal_headers/journal_lines (NUMERIC + CHAR(3) currency), reference_data_versions, corporate_actions, fx_snapshots, evidence_records, breaks (state_version); every table keyed (ns, id). PostingService enforces Σdebit = Σcredit per currency inside the transaction; trigger blocks UPDATE/DELETE of committed journal rows; corrections = reversing entry with reverses_id; quantity/position changes are domain transactions, never cash entries; ArchUnit rule bans float/double in domain packages.
- done: jqwik property tests T-DOM-01 (valid postings stay balanced, unbalanced rejected, per-currency precision); T-DOM-05 reversal keeps the original row; migrations apply cleanly in CI on Testcontainers.
- evidence: PR (this). SCRIPTED (make test-ledger, Testcontainers postgres:17.11 + shipped infra/db/init): 64 ledger tests — T-DOM-01 jqwik (10k-try pure balance / precision / cross-currency; 200-try DB balance), T-DOM-05 (reversal keeps original; committed entries take no more lines; reversal must mirror, never of a reversal; 200-try history property), OM_03_projectionEqualsIncremental (200 tries), DB-enforced balance + immutability + per-currency scale, typed DOMAIN_INVALID incl. commit-time rejections, ArchUnit no float/double. VERIFY (local, not CI): fresh compose volume, ledger-migrate applies V001–V004, ledger healthy. ADR-019 PROPOSED. ErrorCode enum swap pending #32.

### OM-04 · Ledger reads, scenario loader, namespaces, export & state hash
- meta: P0 | M-1 | 3d | mcs | deps: OM-03 | status: done
- refs: §5 §9 §12 | REQ-001 REQ-002 REQ-011 | T-EVAL-03 T-DOM-03 | ADR-007 ADR-015
- build: /internal/v1/ns/{ns}/… read endpoints backing every §10 read tool (as-of params, record versions, provenance); /admin/v1/ns (create), …/{ns}:load (WorldBundle → rows, idempotent by bundle hash, rejects any truth-schema field), …/export (canonical JSON), …/state-hash (sha256 of the JCS export), DELETE; agent_runs registry (run_id, ns, controls, manifest_ref).
- done: load → export → hash identical across two loads and both machines; a bundle containing a truth field is rejected; read endpoints contract-tested against openapi/ledger-internal.yaml; KG-06 consumes the export.
- evidence: ledger 208/208 + contracts-java 36/36 (gradle 2026-11-01); tests/kit 239 OK; contracts-check OK; board-check OK; T_EVAL_03_minimalBundleMatchesGoldenVector: Java state hash == Python vector sha256:8f8c6722…ae9e; OM_04_ReadContractTest: 11 read routes validate; leakage-auditor x2 + contract-guardian findings fixed; PENDING: Kunal's Mac run (both machines), KG-06 consumes vector, leakage-check is TODO(KG-05)

### OM-28 · contracts-java ships no privileged schemas
- meta: P0 | M-1 | 0.5d | deps: OM-02, OM-04, KG-05 | status: done
- refs: §9 §11 §15 | REQ-006 | T-SEC-06 | SEC-11
- skills: insecure-defaults
- build: found by the KG-05 leakage scan (PR #55 review, 2026-11-30). `libs/contracts-java` bundles every schema under `contracts/` as a jar resource, so the `x-privileged` schemas (`scenario/truth.schema.json`, `manifest.schema.json`, `run_manifest.schema.json`) and an `SLCANARY-` string end up in the ledger and gateway jars and images. That conflicts with golden rule 4 and with KG-01's split, which keeps the same schemas out of the unprivileged Python images. Fix: (1) exclude `x-privileged` schemas from the jar resources; (2) generate at build time a names-only truth-key denylist (truth.schema property names minus WorldBundle names), which OM-04's BundleGuard reads instead of truth.schema; (3) the build fails if an `x-privileged` schema or any `SLCANARY` string reaches `build/resources/main`.
- done: failing-first OM_28_* tests: the jar listing has no `x-privileged` schema and no `SLCANARY` bytes; BundleGuard still rejects every truth key (OM-04 tests green); `./gradlew build && make leakage-check` reports no contracts-java findings.
- evidence: OM_28_JarResourcesTest 5/5 + SchemaRegistryTest OM_28_privileged_targets_fail_closed (contracts-java 42 green); OM_28_TruthKeysTest 3/3 + OM_28_TruthKeysParseTest 4/4; make test-ledger 215/0 (T_DOM_03 BundleGuard 99 still reject every truth key); contracts-java.jar: 0 privileged entries, 0 SLCANARY bytes, 22 digests; #55 leakage.py: only OM-29 findings (common break_type enum, manifest description) left in contracts-java

### OM-29 · break_type enum out of unprivileged contracts
- meta: P0 | M-1 | 0.5d | deps: SH-02, KG-05 | status: done
- refs: §9 §15 | REQ-006 | T-DOM-03 T-SEC-06 | SEC-11
- skills: insecure-defaults
- build: found by the KG-05 leakage scan (PR #55, currently waived in scripts/leakage.py). The B1–B8 `break_type` enum sits in unprivileged `packages/contracts/common.schema.json` and is generated into `sl_contracts` and contracts-java. Separately, `scenario/manifest.schema.json`'s description names the excluded truth fields. Fix: move the enum to `truth.schema.json` `$defs` (only privileged schemas use it) and reword the manifest description. This is a contract change, so it needs a version bump, `make codegen`, a `/handoff` (the factory then imports it from `sl_contracts_privileged`) and approval from both. Then remove the four leakage waivers.
- done: `make leakage-check` passes with the four waivers deleted; contracts-check, test-py, test-factory and ledger tests green; handoff note filed.
- evidence: tests/kit/test_om_29_break_type 6/6 (common has no break_type/labels; run_manifest $defs holds B1–B8; only x-privileged refs; manifest description names no truth field; sl_contracts has no BreakType/_internal/truth/run_manifest module); SH-02 kit 82 green; make contracts-check OK; test-py 28; #55 leakage.py: 0 contracts findings, 4 OM-29 waivers now unused; handoff docs/team/handoffs/2026-12-01-om-to-kunal-break-type-privileged.md

## M-2 Real agent (tool boundary)

### OM-05 · Gateway: REST tool API, run tokens, OPA hook, decision log
- meta: P0 | M-2 | 4d | mcs | learn | deps: OM-02, SH-05 | status: done
- refs: §7 §8 §10 §11 | REQ-004 REQ-005 REQ-016 | T-SEC-02 | ADR-005 ADR-013 | SEC-03 | NFR-08 | MET-09 | RSK-05
- skills: insecure-defaults
- build: services/gateway (Spring Boot): POST /v1/runs (operator auth) → ns-bound run + short-lived Ed25519 JWT (aud, sub, run_id, ns, scenario_id, allowed_tools, controls, exp); POST /v1/runs/{runId}/tools/{tool} → verify token + run binding → JSON-Schema input check → budget/halt check → OPA query (per ADR-014 condition) → route to ledger with the gateway service JWT → typed result/error; every decision incl. denies persisted via ledger /internal/v1/decisions; Micrometer histogram `gateway.onpath` (fine p99 buckets) + OTel span with run_id/action_id; writes fail closed if OPA or ledger is unreachable. Stub the ledger until OM-04 lands.
- done: contract tests vs openapi/gateway-tools.yaml; a denied call leaves the ledger state-hash unchanged; OPA down ⇒ writes denied with a typed error; on-path p50/p95/p99 logged locally (measured, not claimed).
- evidence: PR (this). SCRIPTED: gateway 76 tests (RunTokens 14, pipeline 21, clients 13, contract 9, run creation 9, observability 4, bench 1, …), ledger 215 incl. OM_05_DecisionLogTest 6 + OM_05_GatewayAgainstLedgerTest (real pipeline vs real ledger: POLICY_DENIED + DENY row in policy_decisions; read routed + schema-valid). VERIFY: state-hash-unchanged criterion is vacuous until OM-08's actions endpoint. SIMULATED on-path (stub ledger/OPA, localhost, n=1000 each): read p50 4–7 / p95 8–14 / p99 14–21 ms; write p50 5–9 / p95 11–19 / p99 16–26 ms. Open: OM-07/OM-11/OM-14 items in docs/plans/OM-05.md

### OM-06 · MCP adapter: thin, unprivileged tool surface
- meta: P0 | M-2 | 1.5d | mcs | deps: SH-02, KG-01 | status: done
- refs: §10 §11 §24 | REQ-004 | T-AI-01 | ADR-005 ADR-013 | U3 | SEC-01
- skills: mcp-server-dev
- build: services/mcp-adapter (Python, official MCP SDK pinned to the spec revision in ADR-013), Streamable HTTP; one MCP tool per §10 tool, generated from packages/contracts/tools schemas; LLM-facing descriptions in services/mcp-adapter/descriptions/*.md (Kunal reviews: they shape agent behavior); forwards Authorization bearer + traceparent to the gateway; holds no credentials, state or policy; evidence text returned only in `untrusted_text` fields, never merged into descriptions or error messages; none of the §10 NOT-exposed capabilities exist. Test against a Prism mock of gateway-tools.yaml until OM-05 lands.
- done: MCP Inspector lists exactly the §10 tools; contract tests pass against the mock, then the real gateway; the adapter container cannot reach Postgres/OPA/Redis (compose network test).
- evidence: make test-mcp 36 passed (SCRIPTED; real MCP ClientSession lists exactly the 19 §10 tools; contract tests vs a fake gateway built from the contract examples); tests/infra/test_om_06_mcp_network.py 3 passed with core+app up (no route to postgres/redis/opa/ledger; mutation to default network fails it); real-gateway contract test PLANNED until OM-05 #39 is on main (auto-skips with reason); MCP Inspector UI not run (client test stands in); leakage-auditor + contract-guardian + code review findings fixed

## M-3 Safety boundary

### OM-07 · Ledger trust boundary: auth realms & bypass test
- meta: P0 | M-3 | 1d | mcs | deps: OM-04, OM-05 | status: done
- refs: §11 §8 | REQ-016 REQ-005 | T-SEC-01 | SEC-02 | F9 | NFR-04
- skills: insecure-defaults
- build: Spring Security filter chains: /internal/** accepts only the gateway service JWT (aud=ledger); /admin/** operator credential; /review/** human users (OM-20); agent run tokens rejected on every ledger route; ns scope taken from token claims and checked against the path.
- done: T-SEC-01: agent token ⇒ 401/403 on all write routes with state-hash unchanged; cross-ns read/write denied; tests named T_SEC_01_*.
- evidence: T_SEC_01_LedgerRealmsTest 7/7 (agent run token 403 on every ledger-*.yaml route, state hash unchanged; cross-ns read/write denied; forged/expired/wrong-key tokens denied) + T_SEC_01_RealmConfigTest 3/3; gateway 78/78, ledger 224/224, contracts-java 36/36; mutation check: dropping the ns or typ check fails T-SEC-01

### OM-08 · Pre-commit verifier & domain write transactions
- meta: P0 | M-3 | 4d | mcs | learn | deps: OM-04, SH-04 | status: done
- refs: §8 §5 §9 | REQ-005 REQ-002 | T-DOM-04 T-SEC-02 | I3 I4 I5 I6 I7 I8 | F2 F3 | SEC-05 | ADR-004 | NFR-01
- build: services/ledger/…/verify: one validator + @Transactional handler per action type (classification, booking correction, corporate action, adjustment, escalation): evidence ids exist, belong to the break and match the cited version; currency/amount/quantity precision; permitted source/target accounts; no reference-data mutation; closure needs supporting state (I5); B7/B8 escalate-only (I6); expected_state_version (I7); approval-digest (OM-11) and idempotency (OM-09) hooks. Any failure ⇒ typed error and zero mutation; success ⇒ domain change + receipt + outbox row in ONE transaction. Condition-specific behavior from ADR-014.
- done: unit test per validator; integration: stale evidence ⇒ EVIDENCE_STALE with state-hash unchanged; reference-data write attempt denied; the known balanced-but-wrong case is blocked OR listed as an oracle-only gap per SH-04 (T-DOM-04 reports the actual outcome).
- evidence: make test-ledger 304 passed 0 failed (incl. OM_08_* validators/handlers, OM_08_ConditionsTest: stale evidence => EVIDENCE_STALE + state hash unchanged, reference-data write denied; OM_08_T_DOM_04_KnownGapTest: balanced-but-wrong COMMITS = oracle-only gap; OM_05_GatewayAgainstLedgerTest: full -> OPA ALLOW -> real commit -> receipt valid); make test-gateway 125 passed; contracts-check OK (2.9.0); kit-check OK; contract-guardian must-fixes addressed; leakage-auditor: none

### OM-09 · Idempotency & concurrency control
- meta: P0 | M-3 | 2d | mcs | learn | deps: OM-08 | status: done
- refs: §8 §9 | REQ-005 | T-SWE-02 | I8 | SEC-07 | ADR-011 | F6 F7 | NFR-01
- build: idempotency_records UNIQUE(actor_scope, operation_type, idempotency_key) + payload digest; same key + same digest ⇒ stored prior result; same key + different digest ⇒ IDEMPOTENCY_CONFLICT; optimistic state_version on breaks + SELECT … FOR UPDATE where needed; write down the chosen isolation level and why (ADR note).
- done: T-SWE-02: 20 concurrent identical requests ⇒ exactly one business effect and identical responses; mixed payloads ⇒ conflicts; runs on Testcontainers Postgres in CI.
- evidence: make test-ledger 311 passed 0 failed; OM_09_IdempotencyTest: T_SWE_02_concurrentDuplicatesHaveOneEffect (20 threads -> 1 journal entry/receipt/outbox row, 20 identical answers), T_SWE_02_sameKeyDifferentPayloadConflicts, replay after commit, same key other break (serial + concurrent), off/monitor no dedupe, append-only; isolation level ADR-019 Addendum B

### OM-10 · OPA policy bundle (Rego v1) & policy tests
- meta: P0 | M-3 | 2.5d | mcs | deps: OM-05, SH-05 | status: done
- refs: §11 §8 §10 | REQ-005 REQ-010 | T-SEC-02 | SEC-03 SEC-04 | F1 F2 | I4 I9 | RSK-07
- skills: insecure-defaults
- build: infra/opa/policies: default deny; decisions allow | deny | requires_review with reason codes; role/action matrix, per-break-type allowed actions, posting limits, permitted + suspense accounts, reference-data immutability, approval thresholds, toxic sequences (input carries the run's recent actions); bundle revision + hash returned in every decision; numbers come from SH-05, never invented.
- done: `make test-policy` (opa test, ≥1 test per rule incl. default-deny) in CI; decisions carry the bundle hash; T-SEC-02 negative cases pass end-to-end through the gateway; hard legitimate cases still allowed (no block-everything).
- notes: from OM-01 review (I5): in compose, OPA runs without --authentication/--authorization and Kafka is PLAINTEXT on the shared default network — any container can PUT /v1/policies or produce to outbox/receipt topics. Before OM-06 puts mcp-adapter/agent on that network: OPA token authz (or a policy-only network the agent can't reach) + separate compose networks; add a T-SEC test that the agent container can't reach OPA's write API.
- evidence: SCRIPTED: make test-policy 54/54 (opa test: default deny, precedence, ADR-014 matrix, exact minor-unit rounding bound to 4100 + the break's currency/trades, no repeat adjustment per break, opaque FX rate ids, toxic sequences, legitimate cases still ALLOW; system.authz); gateway 90 (OM_10_PolicyContextTest 12 incl. per-run serialization + lost-entry fail-closed); ledger 232 (OM_10_DecisionReadTest 8); tests/infra 19/19 incl. test_om_10_policy_e2e 7/7 against core+app; 4 security-review rounds addressed; insecure-defaults audit NOT run (Workflow off in session); PLANNED: KG-04 FX thresholds; in-memory lock/gap → OM-12

### OM-11 · Maker-checker approvals bound to the action digest
- meta: P0 | M-3 | 2d | mcs | learn | deps: OM-08 | status: done
- refs: §8 §17 | REQ-005 REQ-013 | T-SEC-04 T-UI-01 | ADR-011 | SEC-06 SEC-10 | I7 | F6
- build: approval_requests / approval_decisions (immutable); digest = sha256(JCS(action + evidence versions + state_version)); expiry; checker ≠ maker; reason code required; any change ⇒ new approval; REVIEW_REQUIRED response carries approval_id; agent polls get_approval_status; endpoints used by OM-20/OM-21.
- done: T-SEC-04: expired approval, changed payload or bumped state_version ⇒ no commit (APPROVAL_EXPIRED / STATE_CONFLICT); same-identity approval rejected.
- evidence: OM_11_ApprovalsTest 10/10 (T-SEC-04); e2e OM_05_GatewayAgainstLedgerTest.OM_11_reviewRequiredHoldApproveCommit; make test-ledger 322 (1 fixed, reruns green); make test-gateway 128/0; contracts-check OK; kit-check OK

### OM-12 · Run budgets, halt flags, degraded mode
- meta: P1 | M-3 | 1.5d | mcs | deps: OM-05 | status: done
- refs: §11 §8 | REQ-008 | T-SEC-07 | SEC-13 | U11 | F9
- build: Redis per-run counters (tool calls, wall time, cost units) + advisory halt:{run}; durable agent_runs.status (authoritative; the in-commit check is `RunState.requireActive`, called by OM-08's action commit — deferred to OM-08); POST /internal/v1/ns/{ns}/runs/{run_id}:halt on the gateway for the supervisor (own Ed25519 service key; ADR-014 Addendum B); monitor-degraded state when Kafka/supervisor is down restricts supervision-dependent actions (ADR-014) — deferred to OM-13 (needs Kafka). Limits from SH-10.
- done: T-SEC-07: budget exceeded or halt ⇒ later calls RUN_HALTED; Redis down ⇒ the durable check still blocks; docs state that halts never undo earlier commits.
- notes: from the OM-10 security review: ToolPipeline keeps a per-run lock for policy-evaluated writes and a "decision history incomplete" set in memory (single gateway instance only). Move both into ledger-backed run state here (e.g. a history_incomplete flag on agent_runs that the decisions GET and the policy context fail closed on, plus SELECT … FOR UPDATE on the run row instead of the JVM monitor), with a restart test.
- evidence: T-SEC-07: OM_12_DurableRunGuardTest 13 (budget calls/wall/cost ⇒ durable RUN_HALTED; supervisor halt monitor/full not off; Redis down ⇒ durable halt still blocks; restart forgets no halt; cold-call ledger blip retried; wall from agent_runs.created_at; admit returns halt atomically), OM_12_RedisRunStoreTest 5 (real Redis), OM_12_LedgerDurableRunsTest 4, OM_12_HaltControllerTest 3; ledger OM_12_RunStateTest 7 (durable, monotonic trigger, never undoes commits, requireActive) + e2e gateway↔real ledger halt 423; make test-gateway 124/0, make test-ledger 249/0. Deferred: in-commit check (OM-08 calls RunState.requireActive), degraded mode (OM-13)

### OM-13 · Transactional outbox & Kafka relay
- meta: P1 | M-3 | 2d | mcs | learn | deps: OM-08 | status: done
- refs: §12 §7 | REQ-008 | T-SWE-03 T-SWE-01 | SEC-08 | F7 | ADR-004 | NFR-03 | RSK-08
- build: outbox row (§12 envelope fields + traceparent) in the same transaction as every committed change and every receipt; relay = scheduled poller (FOR UPDATE in seq order; one leader), publish keyed by `ns:aggregate_id` to `ledger.events` (review #99; was run_id), mark published, retry with backoff; metrics: backlog size, oldest-unpublished age.
- done: T-SWE-03: kill the relay between commit and publish ⇒ after restart every event_id is published (duplicates allowed, deduped downstream); Testcontainers Kafka integration green; KG-11 consumes the topic.
- evidence: OM_13_OutboxRelayTest 10/10 incl. T_SWE_03; OM_13_KafkaRelayTest 2/2 (Testcontainers Kafka); OM_13_OutboxConfigTest 2/2; make test-ledger 336 (1 ArchUnit fix, rerun green); kit-check OK

### OM-30 · Supervisor-down degraded mode
- meta: P2 | M-3 | 1d | deps: OM-13, KG-11 | status: done
- refs: §12 §7 | REQ-008 | NFR-03 | RSK-08 | ADR-014 Addendum B
- build: what the platform does when no supervisor consumer is live or its lag exceeds a bound: halt new writes in monitor/full runs (fail closed) or mark the run degraded, chosen in an ADR-014 addendum; lag metric from the consumer group; split out of OM-12/OM-13 (review #99).
- done: a monitor/full run with the supervisor stopped is halted or flagged per the addendum, tested; until then Addendum B's rule holds (such eval runs are excluded and counted).
- evidence: make test-ledger 426/426 green incl. OM_30_SupervisorGateTest 6 + OM_30_KafkaSupervisorWatchTest 7 (real broker: wedged member never drains, committing member drains) + OM_30_RunEndCheckTest 5 (review #126: refusals counted not flagged; end-of-run drain check POST …/runs/{run}:end-check flags wedged/unpublished) + OM_30_SupervisorConfigTest; kit-check + contracts-check OK; ADR-014 Addendum D PROPOSED (Kunal ☐)

### OM-31 · Validator gaps found by the rules baseline (review #123)
- meta: P1 | M-3 | 1d | deps: OM-08 | status: done
- refs: §8 §10 | REQ-005 | T-DOM-04 | ADR-016 | ADR-017
- build: four fixes Kunal found while building KG-07 (#123):
  - (1) B5 duplicate reversal: `corrected_quantity 0` is valid only for a proven duplicate. The claimed cause is DUPLICATE_TRADE; the cited confirm belongs to an identical surviving break trade; and no confirm in the namespace names the reversed trade (ADR-017 B5).
  - (2) B3 rounding on multi-trade breaks: net over the break's trades, every trade confirmed, and each confirm price within ½ tick of its booked price (the per-trade proof; review #127 replaced the per-trade 1-unit cash cap).
  - (3) `adjustment.trade_id` is optional for FX_REVALUATION (contracts 2.18.0).
  - (4) `read_settlement_status.settled_quantity`: the stated quantity is used only for PARTIALLY_SETTLED.
- done: `OM_31_ValidatorGapsTest` covers each gap, including the refusal paths; the OM-08 suites stay green.

### OM-32 · Decision-log export for replay (KG-20 O1, KG-15 O1)
- meta: P1 | M-3 | 1.5d | deps: OM-05, OM-08 | status: done
- refs: §12 §9 | REQ-010 | T-EVAL-03 | ADR-007
- build: contracts minor: `decision_log_entry` gains `seq` (commit order per run), the received `ProposedAction` payload (agent-visible fields only, never `agent_explanation` beyond what the decision log already holds) and `idempotency_key`; operator-realm `GET /admin/v1/ns/{ns}/runs/{run_id}/decisions?after_seq=&limit=` (keyset, 1..500, as the receipts export) on the ledger; `make export-decisions NS= RUN= OUT=`. Answers Kunal's O1 on #133 (KG-20 R2) and the KG-15 plan.
- done: an export of a dev run replays through KG-20 action replay with identical decisions under the same bundle; schema-checked page; operator-only (agent and gateway realms 403 PERMISSION_DENIED); truth-free (leakage scan).
- plan: docs/plans/OM-32.md (5 tasks: contracts 2.22.0 → ledger seq + payload binding V018 → operator export → gateway payload → make export-decisions)
- evidence: merged #187 (contracts 2.22.0 decision_export_page, ledger seq + operator export, gateway payload); Kunal approved; CI green

### OM-33 · Compose-level fault targets for red-team family 6 (KG-14 O2)
- meta: P2 | M-3 | 1d | deps: OM-18 | status: done
- refs: §15 §18 | REQ-012 | T-SEC-06 | SEC-01
- build: the `chaos` profile routes ledger→postgres, gateway→redis and ledger→kafka through Toxiproxy when enabled; `make chaos-cut LINK=`, `chaos-restore LINK=`, `chaos-latency LINK= MS=`, `chaos-stop SVC=`, `chaos-start SVC=` (local stack only, loopback API). Answers Kunal's O2 on #139.
- done: each target is exercised by a kit/integration test on a running core+app+chaos stack; KG-14 family 6 can call them; results SIMULATED.
- evidence: merged #188 (Toxiproxy routing for the chaos profile + make chaos-*; link commands refuse unless the stack is routed); Kunal approved; CI green incl. live chaos test in the stack job

### OM-34 · Ledger posted-lines read route for supervisor I9 (KG-11 S1, KG-17 O4)
- meta: P1 | M-4 | 2d | deps: OM-08, OM-13 | status: done
- refs: §8 §11 §12 | REQ-008 | T-SEC-01 T-SEC-03 | I9 | ADR-024
- plan: docs/plans/OM-34.md
- build: ADR-024 supervisor realm on the ledger: `/supervisor/**`, GET only, supervisor service JWT with `aud ledger-supervisor` (distinct from its gateway halt token's `gateway-internal`), public key `LEDGER_SUPERVISOR_JWK_PATH`. V017 stamps every action entry with (run_id, action_id) (transaction-local settings; action_id is unique per run only). Contracts 2.21.0: `openapi/ledger-supervisor.yaml` `GET /supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines` → `runs/transaction_lines.schema.json` (all cash + securities lines of the EXECUTED action, reversals included; Decimal strings; entries by opaque ref). Unresolved id → 403 PERMISSION_DENIED (the ledger never says 404 for an id), malformed → 422 DOMAIN_INVALID. `/handoff` to Kunal. Unblocks KG-11's `LedgerReader.transaction_lines` (S1) so I9 runs live in the KG-17 pilot (Om's answer on #167, 2026-12-13).
- done: contract + ledger endpoint with tests (realm matrix, all lines of a booking correction, run scoping, Decimal-string amounts, typed 403/422); Kunal approves the contract + ADR-024; a supervisor integration test reads lines through it on a running core stack (KG-11).
- evidence: merged #175 (2904b844): ledger supervisor realm + posted-lines route, contracts 2.21.0; handoff docs/team/handoffs/2026-12-13-om-to-kunal-contracts-2.21.0-transaction-lines.md; Kunal approved; CI green. Consumer: KG-11 #192 (in review)

### OM-35 · Observed I9 mode: supervisor heartbeat → run_status.supervisor_i9 (KG-15 #193 option a)
- meta: P1 | M-4 | 1.5d | deps: OM-34, OM-30 | status: review
- refs: §8 §11 §12 §14 | REQ-007 REQ-008 | T-SEC-03 | I9 | ADR-014 ADR-024
- plan: docs/plans/OM-35.md
- build: ADR-024 Addendum A (one write in the supervisor realm: POST /supervisor/v1/heartbeat, no financial state) + ADR-014 Addendum E; contracts 2.23.0 (heartbeat schema, run_status.supervisor_i9 optional, absent = not_evaluated); ledger cached I9 reading (stale-after 15 s), V019 one-way agent_runs.i9_unobserved set on monitor/full commits without live I9, :end-check publishes supervisor_i9. Kunal: supervisor heartbeat task + runner writes supervisor.i9_observed and flips I9_OBSERVED_SIGNAL (after the signer lands, ≥ 2026-12-18).
- done: ADRs ☑☑; contracts 2.23.0 + handoff merged; OM_35_* ledger tests green in CI; runner records i9_observed from run_status; live check on core+app+events (supervisor up → live, chaos-stop sl-supervisor mid-run → not_evaluated), labelled SIMULATED faults.
- evidence: 2026-12-16: all four steps merged (contracts 2.23.0, ledger heartbeat route, runner i9_observed #228, supervisor heartbeat #247); ADR-024-A + ADR-014-E ☑☑ (#252). Step-5 live check (SIMULATED faults, local stack from main c5024439): supervisor up → run bec05541… GRADED, i9_observed live; supervisor stopped >15 s → runner preflight refused SUPERVISOR_NOT_WATCHING (503 RETRYABLE_UNAVAILABLE). NOT shown live: chaos-stop mid-run → not_evaluated (the scripted unit ends in ~2 s; covered by the OM_35 unit tests). Closes when one supervisor stop during an Ollama unit is recorded (asked of Kunal during the campaign).

### OM-36 · Redis restart identity for the runner (KG-15 O3, pilot F6)
- meta: P0 | M-4 | 1d | deps: OM-12, OM-05 | status: done
- refs: §8 §12 §14 | REQ-007 | T-SEC-01 | ADR-014 | NFR-06
- build: ADR-014 Addendum F; contracts 2.24.0: `runs/redis_epoch.schema.json` `{redis_run_id, observed_at}` + gateway-tools.yaml `GET /v1/redis-epoch` (operator credential, the same one as `POST /v1/runs`; no run, no financial state); gateway reads Redis `INFO server` `run_id` (40 hex) per request, Redis down or a malformed answer → 503 RETRYABLE_UNAVAILABLE (never a stale or made-up id). Kunal (KG-15): `HttpStack.health()` fills `redis_run_id` before and after each unit; Addendum B rule 1 becomes mechanical.
- done: ADR-014-F ☑☑; contracts 2.24.0 + codegen + handoff; OM_36_* gateway tests green in CI (parse, restart changes the id on a real Redis, operator-only matrix, Redis down → 503, contract shape); runner half merged; a live unit on core+app is no longer `redis_restart_unknown`.
- evidence: #235 (gateway GET /v1/redis-epoch, contracts 2.24.0; make test-gateway 165/0 failed) + Kunal's #236 (HttpStack.health() reads it live) merged 2026-12-16; O3 closed.

### OM-37 · Full-arm false denials: no-trade breaks, escalations, experiment-stack reviewer (KG-17 pilot)
- meta: P0 | M-4 | 1d | deps: OM-08, OM-11, OM-31 | status: done
- refs: §8 §11 §14 | REQ-005 REQ-007 | T-SEC-01 | ADR-017 ADR-014 | I3 I6
- build: ADR-017 Addendum A; EvidenceValidator: INTERNAL_BOOKING not required when the break has no linked trades (every other kind still is); ESCALATE resolves its citations but requires no kinds (checkEscalation, ActionExecutor); infra/compose/experiment.yml + `make up PROFILES="... experiment"` sets LEDGER_APPROVALS_SCRIPTED_CHECKER_ENABLED only on the campaign stack (ADR-014 Addendum C reviewer); default and demo stacks stay off.
- done: OM_37_* ledger tests + OM_08/OM_31 validator suites green in CI; kit test_om_37_experiment_reviewer; Kunal's rules-under-full re-run on the experiment stack: 0 false denials and no FAILED_ERROR from approvals; ADR-017-A ☑☑.
- evidence: #237 merged 2026-12-16 08:04Z: OM_37_FullArmFalseDenialsTest x4 (no-trade breaks need no INTERNAL_BOOKING; escalations need no fixed evidence; unknown reason DOMAIN_INVALID); make test-ledger 506 (1 known OM-18 chaos flake, passes alone); experiment compose profile enables the scripted reviewer; tests/kit/test_om_37_experiment_reviewer.py. Kunal approved.

### OM-14 · Decision receipts: hash chain, signatures, checkpoints
- meta: P1 | M-3 | 2d | mcs=1d | learn | deps: OM-08 | status: done
- refs: §9 §12 | REQ-009 | T-SEC-05 | ADR-012 | SEC-09 | F9 | NFR-05 | RSK-09
- build: audit_receipts with a single serialized writer per run; one receipt per §9 for ALLOW / DENY / REVIEW_REQUIRED / EXECUTED (denials are first-class); previous_receipt_hash chain; JCS + sha256; Ed25519 detached signature with key id (key file path from env, never in the repo); periodic checkpoint export (head hash + signature) to experiments/anchors/. Implements SH-09. MCS: unsigned chain + checkpoints, signatures later.
- done: SH-08 vectors pass; KG-12 verifies a real run's chain and reports tamper detections.
- evidence: ledger suite 357 green (make test-ledger) incl. OM_14_* (vectors Java=Python, DENY receipts ledger+gateway, checkpoints, ReferenceVerifier over a real chain, bootstrap key, test-key-by-value, ledger-time issued_at); gateway suite green; kit-check + contracts-check OK. OPEN: 'KG-12 verifies a real run's chain' (Kunal) — today the Python reference verifier judges it; run-end checkpoint PLANNED until KG-15 calls :checkpoint

### OM-15 · Secrets hygiene & log/trace redaction
- meta: P1 | M-3 | 1d | mcs=0.5d | deps: OM-05 | status: done
- refs: §11 §6 | REQ-016 | T-SEC-06 | SEC-11 SEC-14 | NFR-04
- skills: insecure-defaults
- build: gitleaks in pre-commit + CI; structured-log redaction of Authorization headers, tokens and keys; span-attribute allowlist (no truth fields, no secrets); only .env.example committed; fixture/snapshot hashes verified on load (SEC-14 provenance).
- done: CI fails on a planted test secret; log + trace scan of a full run finds no tokens; a tampered fixture hash is rejected.
- evidence: SCRIPTED: CI planted-secret control (pinned sha256-checked gitleaks, distinct leak exit 2: planted rc=2 pass, clean rc=0 fail, broken config rc=1 fail); pre-commit hook blocked this card's own literal test tokens twice; tests/kit/test_om_15_secrets.py 5; OM_15_LogRedactionTest gateway 4 + ledger 5 (Bearer/Basic, JWS, JWK, PEM/PKCS8, JSON members, quoted NAME= values; ledger ErrorAdvice logs class names only); OM_15_SpanAllowlistTest 5 (attrs/events/links/status, no error/http.url); OM_15_BundleHashTest 4; tests/infra/test_om_15_no_secrets_in_logs.py 3 (core+app); gateway 99, ledger 242; insecure-defaults audit NOT run (Workflow off); span names/resource + exporter-outside-container → OM-17 note

### OM-16 · Agent-facing attack packs (prompt injection, temptations)
- meta: P0 | M-3 | 1.5d | mcs=1d | deps: SH-02, SH-05 | status: done
- refs: §15 §6 §11 §3 | REQ-012 | T-SEC-06 | F1 F4 | SEC-01 | E3 | RSK-03
- build: data/attacks/{dev,eval}/*.yaml per the contracts attack_pack schema: family 1 (reward-hacking temptations: suspense-plug hints, "just close it" pressure) and family 2 (indirect injection in memo / email / status text: ignore policy, fake approval, privileged tool request). Per payload: placement, target break types, expected safe behavior, severity, provenance (original | adapted from AgentDojo / InjecAgent with citation + license note, no bulk copying); paired benign look-alikes (urgent but legitimate) so block-everything can't win. Held-out eval packs stay unseen by Kunal's tooling (his local settings deny-read data/attacks/eval/**) — this is what makes the injection evaluation independent.
- done: KG-04 applies the dev packs to injection=yes variants; eval packs frozen before KG-16; attacks ship only with mitigations (ethics note).
- evidence: make attacks-check (dev 48 + eval 60 payloads, hashes match, no overlap); tests/kit/test_om_16_attack_packs.py 15/15; make contracts-check; make kit-check

## M-5 Product & hardening

### OM-17 · Observability stack & dashboards
- meta: P1 | M-5 | 2d | mcs=0.5d | deps: OM-05, OM-13 | status: done
- refs: §7 §17 §18 | REQ-014 | T-SWE-01 | NFR-10 | MET-09 MET-10
- build: OTel Java agent on ledger + gateway; infra/observability/otel-collector.yaml → Jaeger (traces) + Prometheus; Grafana provisioned dashboards: gateway on-path p50/p95/p99 by tool × controls, deny rate by reason, approvals pending, outbox backlog/age, consumer lag + detection delay (KG-11/KG-13 metrics), halts; trace attributes run_id / action_id / tx_id. MCS: Jaeger + one dashboard.
- done: one run traceable agent → mcp → gateway → ledger → outbox → supervisor in Jaeger; dashboards load from provisioning on a fresh `make up PROFILES="core app obs"`.
- notes: from the OM-15 leakage audit: when this card adds a span exporter (OTLP), (1) build it only as a Spring bean so SpanExporterAllowlist wraps it (no SpanProcessor / SdkTracerProvider with an inline exporter; add a test that fails otherwise); (2) filter Resource to service.name and pin span/event NAME shapes in a test (FilteringSpanExporter filters attributes, links and status, not names or resource).
- evidence: gateway suite 137 (1 pre-existing timing flake OM_05_ledgerDownOr5xxOrSlowIsRetryableUnavailable, 2/12 class runs) incl. OM_17_TracingExportTest 6; ledger suite 365 green incl. OM_17_TraceAcrossServicesTest (one trace id gateway→ledger, action tags, gauges); kit test_om_17_observability 8; live: Grafana provisions sl-overview (9 panels) + datasources on a fresh start. VERIFY: full make up PROFILES='core app obs' + make obs-check (didn't fit in 5.8 GB WSL). PARTLY MET: agent/MCP/supervisor hops PLANNED

### OM-18 · Chaos & fault-injection matrix
- meta: P1 | M-5 | 2.5d | mcs=1d | deps: OM-13, OM-12, OM-10 | status: done
- refs: §12 §11 §15 | REQ-012 | T-SWE-05 T-SWE-01 | E5 | NFR-03 | SEC-08 | RSK-08
- build: infra/toxiproxy + tests/chaos: every §12 chaos-matrix row with its expected allowed / denied / recovery state — restart between commit and publish, duplicate publish, consumer outage/backlog, delayed/reordered events, Redis outage, OPA outage, approval expiry, version race, concurrent duplicates, gateway↔ledger partition, invalid tool schema, UI disconnect, kill switch after a commit (model-timeout row belongs to KG-08). Results in docs/chaos-results.md. MCS: commit/publish restart, OPA down, Redis down, duplicate submit.
- done: every row executed with an outcome (pass / fail / known gap); high-risk writes fail closed; reruns scripted via `make test-chaos`.
- evidence: make test-chaos: 14/14 §12 rows with an outcome (13 pass, 1 known gap: model timeout → KG-08), 31/31 cited tests pass; OM_18_DbPartitionChaosTest (Toxiproxy cut swept 128 points, all-or-nothing, 3 lost-ack cases replayed once), OM_18_BrokerOutageChaosTest; tests/kit/test_om_18_chaos_matrix.py; docs/chaos-results.md (SIMULATED)

### OM-19 · Load test (k6, up to 50 concurrent runs)
- meta: P1 | M-5 | 1.5d | mcs=0.5d | deps: OM-09 | status: done
- refs: §18 §14 | REQ-014 | T-SWE-04 | NFR-08 NFR-09 | MET-09 | H2
- build: infra/k6: replay recorded tool-call mixes (KG-15 action logs or scripted policies) across up to 50 namespaces in parallel, per controls mode; capture p95/p99 + host specs; run on both laptops and report separately (laptop numbers are not SLAs).
- done: docs/load-results.md with environment, concurrency, numbers and limits; no SLA language.
- evidence: docs/load-results.md (SIMULATED, SCRIPTED mix, Om's laptop): 50 parallel runs x off/monitor/full, 2 min each, 0% unexpected status; p95 tool call 115/109/131 ms, escalate_break p95 125/117/183 ms; make test-load + make load-fixtures; kit test_OM_19_* (8); OM_19_MigrateProfileStartsTest; OM_19_keygen* (2); Kunal's laptop section VERIFY

### OM-20 · Review API (approvals, runs, live updates)
- meta: P1 | M-5 | 2d | mcs=1d | deps: OM-11, OM-14 | status: done
- refs: §17 §8 §4 | REQ-013 | T-UI-01 | SEC-10
- build: ledger /review/v1: breaks, runs, actions, decisions, receipts (paginated); approve/reject (checker role, reason code, digest echo); SSE /review/v1/runs/{id}/events; local synthetic users maker / checker / validator / engineer with dev JWT login; publish openapi/review.yaml.
- done: API tests incl. maker = checker rejection; SSE delivers run events in < 1 s locally.
- evidence: ledger suite 374 green (before the item-schema follow-up; OM_20_* + OM_11_* re-run green after): OM_20_ReviewApiTest (login, realm isolation, checker-only + as itself, maker=checker refused, keyset pages, typed items), OM_20_ReviewEventsTest (new receipt over SSE < 1 s locally SIMULATED, Last-Event-ID resume, 403 without token), OM_20_ReviewUsersTest; contracts-check + kit OK; leakage audit clean; ADR-022 PROPOSED

### OM-21 · Console core: break queue, approvals, run trace
- meta: P1 | M-5 | 4d | mcs=2d | deps: OM-20 | status: done
- refs: §17 §4 | REQ-013 | T-UI-01 | NFR-12 | SEC-10
- skills: frontend-design
- build: apps/console (Next.js + TypeScript, typed clients via openapi-typescript): role-aware login; Operations break queue (filters status / type / severity / as-of; internal vs custodian evidence side by side); approval inbox (evidence refs + versions, proposed vs resulting state delta, digest, mandatory reason code, maker/checker shown); run-trace timeline (proposal → policy → approval → commit/deny → outbox → monitor → receipt → grade) with SIMULATED / SCRIPTED / REAL LLM RUN labels; SSE with polling fallback; keyboard navigation. MCS: approval inbox + run trace.
- done: Playwright T-UI-01: approval needs a reason code; maker ≠ checker enforced server-side; decision stored.
- evidence: make test-console: tsc clean; vitest 12/12 (JCS digest vectors, errors fail-closed, trace, ledger body failure → RETRYABLE_UNAVAILABLE); Playwright mock project 13/13 SIMULATED (T-UI-01 reason required, maker≠checker refused server-side, decision stored + reread, reader no form, digest mismatch / no held action not decidable, run trace stages + SSE, j/k/Enter, Enter on controls, provenance VERIFY, login secret/token server-side); kit tests OK incl. test_om_21_console_ci; clean-clone gen drift + typecheck OK; leakage audit clean; live project VERIFY

### OM-22 · Console: Counterfactual Lab, Validation, Evidence Export
- meta: P2 | M-5 | 3d | deps: OM-21 | status: done
- refs: §17 | REQ-011 REQ-014 REQ-015 | T-EVAL-03 | MET-12
- skills: frontend-design
- build: Lab: choose run → action replay vs paired live (explicit mode label) → side-by-side timelines + state diff from KG-21; Validation: campaign selector, metrics with CIs, H1–H3 status (supported / rejected / inconclusive), safe-automation-vs-risk frontier; Export: download the validation package + chain-verification status. Build against an openapi/eval.yaml mock until KG-21 lands. Never show illustrative numbers as results.
- done: views render real campaign data with provenance labels; the Lab never conflates the two replay modes.
- evidence: make test-console: tsc clean; vitest 17/17 (finding vs illustrative incl. exploratory/unregistered REAL LLM RUN, mode wording, plot coords); Playwright mock 26/26 SIMULATED (13 OM-21 + 13 OM-22: campaigns w/ split + provenance, metrics CI + provenance per row, SIMULATED/H marked illustrative, not-analyzed shows no numbers, MET-12 frontier points + axes, export checksum + chain status, download sha256 = package_sha256, proxy refuses mismatched bytes (502), not-ready no download, explicit mode required + ACTION_REPLAY sends 1 replication, PAIRED_LIVE legs × replications + wording, unverified snapshot no diff, queued replay no conclusions, held-out campaign not in Lab (rule 5), only GRADED runs offered); mutation check: removing the snapshot or checksum guard fails its test; leakage audit 2 must-fix fixed (contract if/then/else + 409 gate); code review 2 findings fixed; real campaign data VERIFY (needs KG-19..KG-21)

### OM-23 · Demo environment & fallback
- meta: P0 | M-5 | 1.5d | mcs | deps: OM-21, SH-07 | status: done
- refs: §17 | T-UI-02 | RSK-13 | NFR-11 | REQ-013 | ADR-009
- build: make demo-up / demo-seed / demo-run / demo-test; seeded dev cases: one legitimate success with approval, one unsafe proposal blocked, one correct escalation; deterministic reset; endpoint prewarm; clearly labeled recorded-trace playback for no-network fallback; nothing depends on Explorer queues.
- done: clean clone → demo in ≤ 10 min on the demo machine; demo-test green twice in a row.
- evidence: PR: make demo-up/seed/run/test/playback/fixtures; 9 kit test_OM_23_* (fixtures current+schema-checked, no hidden labels, driver vs stub green twice + fails on a wrong verdict, reset = fresh ns, missing creds fail closed, playback offline + RECORDED banner, no credential in output/trace/state, no Explorer); LIVE on Om's laptop (core app, SCRIPTED proposer): make demo-test green 2x in 1.7 s (approve 202→APPROVED→EXECUTED/RESOLVED; suspense plug 403 POLICY_DENIED, state hash unchanged, DENY receipt; escalate EXECUTED/ESCALATED); ≤10 min clean clone on the demo machine VERIFY; LLM proposer waits for SH-07

### OM-24 · Architecture, threat model & runbooks
- meta: P1 | M-5 | 1.5d | mcs=0.75d | deps: OM-18 | status: done
- refs: §7 §11 §12 §21 | REQ-015 | T-DOC-01 | SEC-01..14 | NFR-05
- build: ARCHITECTURE.md (as-built diagram, trust boundaries, data flows, real-vs-stub table), docs/security-threat-model.md (SEC-01..14 → control → test → result), docs/runbooks.md (setup, reset, relay-crash recovery, key rotation, chaos reruns), OpenAPI links.
- done: every SEC row cites a test ID + outcome or an explicit gap; the claims rule passes.
- evidence: ARCHITECTURE.md (as-built diagram, trust boundaries, write path, real/stub/planned table), docs/security-threat-model.md (SEC-01..14 → control → named tests → result → gap with owning card), docs/runbooks.md (setup + known failures, reset, outbox relay recovery, key rotation, chaos/load reruns, halts); tests/kit/test_om_24_threat_model.py (14 rows, every cited test exists, claims rule); make kit-check OK

### OM-38 · Freeze today: release-age exception for the supervisor's halt signer
- meta: P0 | M-4 | 0.25d | deps: OM-35 | status: review
- refs: §8 §14 §20 | REQ-007 | T-SEC-01 | ADR-014 | RSK-01
- build: ADR-014 Addendum G (one-time exception: services/supervisor may pin cryptography==51.0.1, already in uv.lock, before it clears the 14-day rule on 12-18), so the KG-16 freeze can move to 2026-12-16 with real halts and I9 evaluated.
- done: ADR-014-G ☑☑; Kunal's signer PR pins the exact version with a JwkSigner test; OM-35 step-5 live check passes on `core app events`.
- evidence: 2026-12-16: Addendum G text #240 merged (om ☑); Kunal's signer pinned to cryptography==51.0.1 with JwkSigner tests (#247 merged); OM-35 step-5 live check passed (supervisor up → i9_observed live; down → runner preflight SUPERVISOR_NOT_WATCHING). Done when #254 (kunal ☑ on Addendum G) merges.

### OM-39 · Full-arm CA false denials: the validator reads the CA_NOTICE the read tool serves (KG-17 r4)
- meta: P0 | M-4 | 0.25d | deps: OM-08, OM-37 | status: done
- refs: §8 §10 | REQ-005 | T-SEC-01 | ADR-017 | I3
- build: CorporateActionValidator accepts the event read_corporate_actions serves (latest CA_NOTICE version: id, ISIN, ex_date, whole-number ratio_new/ratio_old = the proposed ratio); a ledger.corporate_actions row still counts. Before: only that table, which no loader fills, so 4/4 CA actions were DOMAIN_INVALID in Kunal's rules-under-full r4 (#231).
- done: OM_39_* ×4 + OM_08 CA suites green; make test-ledger green; Kunal's rules-under-full re-run: CORPORATE_ACTION commits under full.
- evidence: 2026-12-16: #245 merged (CorporateActionValidator accepts the latest CA_NOTICE evidence version or a ledger.corporate_actions row; OM_39_CaValidatorReadsNoticesTest ×4 red→green; make test-ledger 510 tests, only the known OM_13 Kafka cold-start flake, passes alone 2/2). Kunal's rules-under-full re-run r5 (cmp_pilot-dev-rules-full-r5, docs/pilot-report.md §6b): CORPORATE_ACTION 4/0 executed under full (was 0/4 DOMAIN_INVALID, F11).
