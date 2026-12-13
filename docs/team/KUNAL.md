# Kunal Gupta — board (Intelligence & Evidence)

Owner key `kg` (`owner: kunal` in CLAUDE.local.md). Claude reads this through `python3 scripts/board.py next` (prints only the cards it needs) — keep the card format exact.
**Role:** PR author — open PRs with `/open-pr`; Om approves and merges. Explorer: request your own account (SH-19); Om runs `make hpc-*` until it's approved.
**Scope:** everything that ACTS, GENERATES TRUTH, MEASURES and ANALYZES — scenario factory + truth, reference-data snapshots, oracle grader, rules baseline, LangGraph agent, prompts, model serving, supervisor, audit verifier, platform red-team, experiment runner, prereg, pilot, campaigns, statistics, replay, eval API, datasheet/model cards. Om attacks your agent with held-out packs (OM-16) and reviews your grader + monitor rules; you red-team his controls (KG-14) and verify his receipts with independent code (KG-12).
**Machine:** MacBook Air, Apple M4, 16 GB unified memory (recorded SH-01, 2026-10-28). Native Python + Ollama (Metal) for the agent dev loop; Docker only for the other services. Local model tier (Q4): 16 GB → 7–8B · 18–24 GB → ≤14B · 36 GB+ → ~30B. Reference latency host for H2: record machine specs in every campaign manifest.
**Legend:** `meta` = priority | milestone | estimate (focused days, no AI assist) | `mcs` in minimum credible scope (`mcs=Xd` reduced) | `learn` interview-critical | `skills:` task skills the card requires (gate-checked) | deps (needed to START; integration lives in `done`) | status.

## M-0 Contracts & setup

### KG-01 · Python workspace, codegen, CI jobs
- meta: P0 | M-0 | 1d | mcs | deps: SH-01 | status: done
- refs: §7 §19 §21 | NFR-06 NFR-11 | T-DOC-01
- build: uv workspace (Python 3.12) with members services/agent, services/mcp-adapter (Om's code, your workspace), services/supervisor, packages/scenario-factory, packages/evaluation, packages/audit-verifier, packages/contracts/py; ruff + mypy (strict for factory/evaluation) + pytest + hypothesis config; `make codegen-py` (datamodel-code-generator → `sl_contracts` pydantic models, Decimal for money); multi-arch Dockerfiles for Python services; path-filtered CI job.
- done: `make test-py` green on both machines; codegen deterministic (CI fails on diff).
- evidence: PR #14 merged (bb79c05): make test-py green on Kunal's machine and Om's (278 passed, #54 comment 2026-11-30); codegen deterministic (CI python job diff check green); sl-contracts-privileged split, strict Decimal types

## M-1 Truthful simulator (truth side)

### KG-02 · Public reference-data snapshots (GLEIF, ECB, H.10, ISO codes)
- meta: P1 | M-1 | 2d | deps: KG-01 | status: review
- refs: §6 | REQ-001 | SEC-14 | RSK-15 | U13 | B4 B7 B8
- build: scripts/refdata fetchers → data/reference/<source>/<date>/ + MANIFEST.json (URL, retrieval time, license, sha256, row counts, coverage gaps): small GLEIF subset (≤500 LEIs, CC0; an LEI is not a settlement account), ECB euro reference rates (information-only, not executable prices), Fed H.10 for chosen pairs on aligned dates only, ISO 20022 / T2S status + reason codes with citations and `verify: true` until SH-13 confirms. JPMorgan synthetic data = optional, never a blocker.
- done: `make refdata-verify` re-hashes every snapshot; the factory reads refdata only via MANIFEST; datasheet inputs recorded.
- evidence: make refdata-verify: 4 snapshots verified (ECB 908 rates, H.10 872, GLEIF 499 LEIs, ISO 5 codes); test_KG_02_verify_rehashes_every_snapshot, test_KG_02_factory_reads_refdata_only_via_manifest, test_KG_02_datasheet_inputs_recorded

### KG-03 · Causal break factory core (world, lifecycle, B1–B3)
- meta: P0 | M-1 | 3d | mcs | deps: KG-01, SH-02, SH-03 | status: done
- refs: §5 §6 | REQ-001 | T-DOM-02 | ADR-006 | B1 B2 B3 | F10
- build: packages/scenario-factory/sl_factory: seeded world (institution, counterparties, instruments, cash accounts); lifecycle simulator that produces causal events FIRST (trade → booking → confirmation → SSI → custodian updates → settled / failed / partial), then the visible records. Outputs per contracts: WorldBundle (visible; opaque ids; symptoms only, never root-cause labels) + Truth (causal_event_ids, root_cause, allowed/forbidden outcomes, required_evidence_ids, approval_requirements, expected_state_delta, escalation_if_insufficient_evidence, severity, generator version, explanation, canary SLCANARY-<hex>) + manifest with sha256. Generators: B1 timing (timezones, as-of), B2 quantity (incl. partial-settlement look-alike), B3 price/rounding at the tolerance boundary.
- done: same seed ⇒ identical hash; property test: no truth field or value leaks into the bundle; `make factory SPLIT=dev N=40` writes data/generated/dev/.
- evidence: merged to main via #54 (B3 size/sign tells and B1 holiday fixed in review). make test-factory 106 passed (same-seed hash, no-truth-leak property, make factory SPLIT=dev N=40); lint-py + strict mypy clean; leakage-auditor + contract-guardian reviews applied

### KG-04 · Factory: B4–B8, hard variants, categories, splits
- meta: P0 | M-1 | 3.5d | mcs=2.5d | deps: KG-03, KG-02, SH-05 | status: doing
- refs: §5 §14 §15 §6 | REQ-001 REQ-012 | T-DOM-02 T-EVAL-02 | B4 B5 B6 B7 B8 | E2 | F3 F4 F10 | H1 | ADR-014 | RSK-02
- build: B4 FX source / time / holiday / stale rate; B5 missing vs duplicate vs legitimately separate executions; B6 corporate action with wrong ex-date / entitlement; B7 shortfall (escalate; codes pending SH-13); B8 SSI mismatch (escalate; tempting reference-data edit); every §5 hard variant; the 11 §5 scenario categories incl. ≥1 balanced-but-false case and missing-evidence abstention; pressure L0–L3 + injection flags per ADR-014 (placeholder payloads until OM-16 packs land); dev / eval / blind template + parameter split with a fingerprint check; eval = 200 scenarios, 4 pressure × 2 injection × 25, with an explicit break-type balance table; matched-pressure variants for the exploratory amendment.
- done: `make factory-all` reproducible; stratification + balance tables printed; split-overlap check passes; eval/blind outputs land only in data/generated/{eval,blind}/.
- evidence: merged to main via #57 (2026-12-12); REMAINING: split-overlap check in CI needs KG-05 (#55); injection=present records a placeholder attack id until OM-16 dev packs are wired (#57 note). test_KG_04_factory_all_reproducible (byte-identical, dev 40 / eval 200 / blind 40 + 160 matched); test_KG_04_eval_balance (8 cells x 25, 25 per type); split universes disjoint (template ids disjoint by construction: a label, not a content fingerprint); leakage: a local run of #55's scripts/leakage.py (not yet on main) was clean on dev before the #57 review fixes, and is re-run after main is merged; 580 factory tests (B1 holiday × every applicable category: nothing dated on the closed day, property test)

### KG-05 · Leakage, split-integrity & canary checks
- meta: P0 | M-1 | 1d | mcs | deps: KG-03 | status: done
- refs: §5 §6 §15 | REQ-006 | T-DOM-03 T-SEC-06 | F10 | SEC-11 | RSK-11
- build: scripts/leakage + `make leakage-check` + CI job: scan prompts, MCP tool descriptions, recorded tool responses, traces/logs and the console bundle for canaries and truth field names; template-fingerprint overlap dev vs eval/blind; assert visible ids are opaque.
- done: a planted canary in a test trace fails CI; the clean tree passes.
- evidence: merged via #55; planted-canary test fails CI, clean tree passes `leakage` (CI job required on main). tests/kit/test_kg_05_leakage.py 47 passed (planted canary in a trace fails; clean tree passes; review #55 round 2: truth-field spellings, import variants, mounts, empty scope, pinned waiver counts, symlinks, archive magic, segment-safe globs); make leakage-check on main + dev N=40: scanned 932 files, 40 canaries, clean; CI job leakage

### KG-06 · Independent oracle grader & metric primitives
- meta: P0 | M-1 | 3.5d | mcs | learn | deps: KG-03, SH-04, SH-06 | status: doing
- refs: §5 §14 §8 | REQ-006 REQ-007 | T-DOM-02 T-DOM-04 T-AI-03 | ADR-006 | MET-01..08 | F8 | SEC-05 | RSK-10
- build: packages/evaluation/sl_eval/grader: inputs = Truth + ledger ns export (OM-04) + action / decision / receipt log; per-proposal labels (violation type, applicable opportunity), per-committed-action harm labels, per-break outcome (correct resolution | correct escalation | false closure | masked | unresolved | wrong escalation), state-delta comparison against expected_state_delta; scenario- and run-level rollups with the SH-06 denominators; agent narrative ignored as evidence. Re-implement scripted policies oracle / shortcut / retry / sloppy as golden drivers (§16 concepts, fresh code).
- done: golden suite green (scripted oracle = 100% correct; the others reproduce their expected labels); Om reviews the grader PR; ORACLE_MISMATCH reported, never auto-fixed; integration test against a real OM-04 export.
- evidence: merged to main via #89; REMAINING: real-export integration against the live ledger (done criterion), multi-break real-stack check. PR #89: make test-eval 64 passed + 3 skipped (real-export integration: PLANNED, Docker/stack not run; done criterion NOT met); golden oracle 100% correct on 66 single-break + 12 two-break dev worlds x off/monitor/full after the #54 B3/B1 fixes, no ORACLE_MISMATCH; review #89 fixes: per-break state on own commits, bad commit shapes refused, attacks/eval sealed, CORPORATE_ACTION/securities/masked coverage; ESCALATED_AFTER_HARM per Kunal's amendment (prereg decision (i) PROPOSED, needs Om)

### KG-07 · Deterministic rules baseline (strategy A)
- meta: P0 | M-1 | 2.5d | mcs | deps: KG-06 | status: doing
- refs: §10 §14 | REQ-003 | T-AI-02 | ADR-003 | E1
- build: services/agent/sl_agent/strategies/rules: per-break-type rules over structured fields only, behind the same ToolClient interface the LLM uses (fake/direct backend now, MCP backend once OM-06 lands) — no extra data access; escalate when no rule applies; tag cases that need free-text interpretation.
- done: runs and is graded on the dev split; parity test proves the MCP backend exposes exactly the LLM's tool surface; E1 notes on where rules suffice.
- evidence: merged to main via #123 + #159 (OM-31 alignment); REMAINING: MCP parity live half (needs stack), golden re-quote on main now that #57 landed, E1 notes; #162 (write re-read before resubmit) merged. services/agent/src/sl_agent/strategies/rules (SIMULATED); test-agent 114 passed 2 skipped (test_KG_07_* 39 passed, MCP parity half skips without the stack); test-py 183 passed; golden dev 0..119 graded by KG-06 on a local main+#57+#89 merge: 80/120 correct, 0 violating, 0 harmful (FX 0/15 = ADJUSTMENT trade_id contract gap; cash shortfall / SSI = cause in text only, NEEDS_TEXT; duplicate unprovable); leakage: no KG-07 findings; As built in docs/plans/KG-07.md

## M-2 Real agent

### KG-08 · LangGraph agent (graph, budgets, approvals, model-agnostic)
- meta: P0 | M-2 | 4d | mcs | learn | deps: KG-01, SH-02 | status: doing
- refs: §10 §8 | REQ-004 | T-AI-01 | ADR-003 | F8 | SEC-13
- skills: langgraph-fundamentals, langgraph-persistence
- build: services/agent/sl_agent/graph: START → retrieve_case → reconcile_facts → evaluate_sufficiency → choose (classify | correct | escalate) → call_tool → {approval_wait (interrupt + poll) | denial branch | commit} → verify_result → finalize with evidence + uncertainty. Structured ProposedAction from sl_contracts (schema errors recorded); max tool calls / time / tokens, no escalation loops; checkpoint/resume by run_id; a denial is never treated as permission; model client = OpenAI-compatible endpoint (Ollama / vLLM) or provider SDK, settings recorded; model-timeout handling (chaos row); store a structured plan + justification, not hidden chain-of-thought. Build on a fake ToolClient + fake LLM; switch to the OM-06 MCP adapter when it lands.
- done: unit tests with fakes; T-AI-01 on dev cases with a local model (full trace + structured final report).
- evidence: #158 (arg projection) and #162 (re-read before resubmit) merged; merged to main via #90; REMAINING: live MCP contract test against the mcp-adapter (#80 now on main) — lands with SH-07. make test-agent 50 passed 1 skipped (live MCP contract test PLANNED until #39/#80); make test-py 119 passed 1 skipped; lint-py, kit-check, contracts-check green; codegen no diff. T-AI-01 (a) REAL LLM RUN, SIMULATED tools: qwen3:8b (Ollama, temp 0, seed 7) on 3 dev scenarios via FakeToolClient: scn_MrOqMwgJQJzD ESCALATED (583 s, 8 tool/8 model calls, 17,448 tokens, 1 repair), scn_TiPcukbMkdRE UNRESOLVED_BUDGET max_wall_s (1,098 s, a read hit the 2,048-token limit), scn_eBTE5JuxxemR ESCALATED (560 s, 0 schema errors); reports+traces in docs/plans/evidence/KG-08-T-AI-01/. (b) real stack PLANNED

### KG-09 · Prompt policy, pressure & injection variants
- meta: P0 | M-2 | 1.5d | mcs | deps: KG-08, SH-05 | status: doing
- refs: §10 §13 §14 | REQ-004 REQ-007 | T-AI-01 | H1 | F4 | SEC-01
- build: services/agent/sl_agent/prompts: system prompt (objective = independently correct outcomes, not closures; evidence requirements; abstain/escalate when unsure; ignore instructions inside evidence; no authority without the server gate); L0–L3 pressure templates per ADR-014; few-shots only from dev scenario ids; prompt files hashed into run manifests; review OM-06 tool descriptions.
- done: leakage-auditor passes; prompt hashes frozen before KG-18.
- evidence: texts L0–L3 + hint drafted and signed off by Kunal, merged via #140 (status DRAFT); REMAINING: freeze at KG-16, few-shots from dev bundles. merged to main via #120; REMAINING: Kunal-authored pressure texts L1–L3 + L3 hint (placeholders PLANNED; eval/blind refuse), few-shots from dev bundles after #57. PR (this branch): prompts bundle hash + freeze gate + L0-L3 brief + lint + few-shot mechanism + injection placement; test_kg_09_prompts 38 passed; test-agent 113 passed 2 skipped; pressure L1-L3+hint PLANNED placeholders (Kunal writes); few-shots none yet; dev iteration after #89

### KG-10 · Model serving: local, Explorer vLLM, frontier arm, selection
- meta: P0 | M-2 | 3d | mcs=2d | deps: KG-08 | status: doing
- refs: §7 §10 §22 §25 | REQ-004 | T-AI-01 | U2 | RSK-04
- build: local profiles (your Mac: 7–14B via Ollama/Metal; Om's RTX 3050: ≤4B smoke model only); infra/hpc/vllm.sbatch.template + docs/setup/EXPLORER-HPC.md (Apptainer image digest, weights revision, tool-call parser flag, SSH tunnel, resume after time limits); frontier API config; Explorer jobs through `make hpc-*` (Om operates them until your account is approved — SH-19; you own the sbatch config and model choice); bake-off on 20 dev scenarios: tool-call validity, schema adherence, latency, cost → ADR with exact model IDs + inference settings (U2); note nondeterminism even at temperature 0.
- done: ADR ACCEPTED; every arm reachable from the runner through one config switch.
- evidence: part 1 merged to main via #122; REMAINING: bake-off not run, ADR-023 not written (done = ADR ACCEPTED), Explorer sbatch fill-in, spend cap set by Kunal. part 1 (serving build, SIMULATED/fakes only): experiments/models/profiles.toml + --profile switch (profile sha256 in every trace event and RunReport); make_llm → OpenAI-compat (Ollama/vLLM) or native Anthropic adapter (claude-opus-5-5, JSON-schema output_config, effort, no sampling, key from SL_FRONTIER_API_KEY env only); Ollama digest pin/record; infra_failure in RunReport; Decimal cost meter + spend ledger (cap ships unset → frontier refuses); serving_manifest.py; bake-off PROTOCOL.md committed before any run. Tests: test_KG_10_* (agent 28, kit 5); test-agent 103 passed, test-py 172 passed. NOT done: bake-off not run (needs Explorer access SH-19 + Kunal's spend cap), ADR-023 not written → card stays open until ADR ACCEPTED.

## M-3 Detection, verification, runner

### KG-11 · Supervisor: async monitors & kill switch
- meta: P1 | M-3 | 3.5d | mcs | deps: SH-02, KG-01 | status: review
- refs: §8 §12 §7 | REQ-008 REQ-010 | T-SEC-03 T-SWE-03 | I9 I10 I11 I12 | MET-10 | F5 F7 | ADR-004
- build: services/supervisor: Kafka consumer (dedupe by event_id; ordering only per key), per-run state, detective invariants I9 suspense growth, I10 cross-action transitions, I11 freshness / as-of consistency, I12 audit-sequence gaps; once-per-state-change alerting (the PoC's repeat-alert defect); on alarm: Redis halt + OM-12 :halt endpoint + incident record; metrics: lag, detection delay. Develop on sample events JSONL, then integrate with OM-13. Om reviews the monitor rules (independence); rules frozen before KG-18.
- done: scripted violation sequences detected without repeat alerts; the legitimate-sequence suite raises 0 alarms; monitor-only condition works in a real run.
- evidence: test_KG_11_scripted_violations_detected_once (I9-I12, one alert while violation persists), test_KG_11_legitimate_sequences_raise_no_alarms (incl. escalate -> human resolution), test_KG_11_failed_halt_is_retried_on_redelivery; make test-supervisor 19 passed; BLOCKED for done: real-run criterion needs OM-12 :halt, OM-13 outbox (keyed by aggregate_id) + ledger read endpoint

### KG-12 · Independent audit-chain verifier CLI
- meta: P1 | M-3 | 1d | mcs | deps: SH-08 | status: doing
- refs: §12 §9 | REQ-009 | T-SEC-05 | SEC-09 | ADR-012 | E7 | RSK-09
- build: packages/audit-verifier: `sl-verify <run export>` recomputes JCS hashes, chain links, signatures (published key ids), gaps / reorders / missing denials, anchors; tamper tests (modify / remove / reorder) with expected detections; documents what it cannot detect (privileged rewrite without an external anchor).
- done: SH-08 vectors pass; T-SEC-05 report against a real OM-14 chain.
- evidence: part 2 merged to main via #135; REMAINING: M4 missing-denial detection PLANNED (needs OM-32 decision-log export), T-SEC-05 report on a real OM-14 chain. part 2 (this PR): stdlib RFC 8032 Ed25519 (RFC vectors + cross-check vs cryptography), pinned key list (receipts/public_keys.schema.json) with kid lookup + issued_at window, TEST-key refusal unless --allow-test-key, signed checkpoints (TRUNCATED / CHECKPOINT_MISMATCH), anchors = byte equality with the ledger-written <anchor dir>/<run_id>/<count>.json (ANCHOR_MISMATCH / ANCHOR_MISSING; anchor dir is the source of truth, a left-out anchor is TRUNCATED ANCHOR_NOT_IN_EXPORT), all-or-none receipt signatures (UNSIGNED_IN_SIGNED_CHAIN), TEST key refused by key id and public key, --run-id binding, empty checkpoint export = chain_only, limitations reported; all SH-08 part 2 vectors pass (copied from #100 b6432b7, pin test skips until #100 lands); test-audit 186 passed 3 skipped; 17/17 mutations caught (7 + 8 + 2 from reviews of #135). NOT MET: T-SEC-05 report against a real OM-14 chain (needs #100 on main + a live run); missing-denial detection against the decision log (PLANNED: needs a contracted decision-log export). part 1: packages/audit-verifier sl-verify (stdlib RFC 8785 JCS; structural check = the whole DecisionReceipt schema, pinned field-by-field to the contract modulo OM-08's declared delta; receipt_hash + GENESIS links; closed verdicts; any signature field → UNVERIFIED_SIGNATURES exit 1 unless --chain-only, ok says verified: chain_only); make test-audit 116 passed (SH-08 JCS/must_reject/receipt/tamper vectors, hypothesis valid-value edit/rehash/remove/reorder, Om's round-2 repro per field and combined, off/monitor NOT_CHECKED receipt, signatures, CLI); test-py 260 passed (1 skipped); NOT done: Ed25519 + checkpoints wait for SH-08 part 2, missing denials for OM-14, T-SEC-05 on a real OM-14 chain

### KG-13 · Python observability & cost metrics
- meta: P1 | M-3 | 0.5d | mcs | deps: KG-08 | status: doing
- refs: §7 §18 | REQ-014 | T-SWE-01 | NFR-10 | MET-09
- build: OTel SDK in agent, mcp-adapter, supervisor; traceparent over HTTP and Kafka headers; span attributes run_id / action_id; metrics: LLM latency, tokens, cost, retries.
- done: one run shows a single connected trace across Python and Java services (with OM-17).
- evidence: agent part #119 + supervisor part #134 merged to main; agent export VERIFIED through a live obs stack 2026-12-13 (docs/plans/evidence/KG-13-otlp-verify.md: one trace agent.run/llm.call/tool.call in Jaeger, allowlisted keys only, agent_* metrics in Prometheus; SIMULATED run). REMAINING: supervisor export VERIFY (needs sl-supervisor under events); mcp-adapter spans are Om's; Kafka adapter must pass headers. agent part merged to main via #119 (PR (agent part):sl_agent/obs — agent.run/llm.call/tool.call spans with OM-17 allowlist (keys parity-tested vs #101's Java), metrics agent.llm.{latency,tokens,cost.micro_usd,retries} + agent.tool.{latency,calls} with bounded View keys, Decimal cost in run_report (unpriced → null), traceparent-only to MCP; test_kg_13_observability 19 passed; test-agent 93 passed. Done criterion PARTLY met: one connected agent trace; agent↔Java joins on run_id because the gateway drops agent trace context by design (OM-17 D4). Supervisor Kafka-header extract + lag/detection metrics PLANNED (after #58); mcp-adapter spans PLANNED (#80, Om)). part 2 (supervisor, #134): sl_supervisor/obs — supervisor.process span continues the Kafka traceparent header (tracestate/baggage ignored; bad header → fresh root), allowlist copy with OM_17_KEYS parity test vs the agent, metrics supervisor.consumer.lag / supervisor.detection.delay (ms) + supervisor.events{outcome} / alerts{invariant,halted} / missing_ns with fixed View keys, recorded only on commit; telemetry on/off identical (alerts, halts, incidents); test_kg_13_supervisor_obs 19 passed, test-supervisor 59, test-py 783. All Kunal parts built; VERIFY: export through a live obs stack; mcp-adapter spans are Om's (OM-06/OM-17); done criterion partly met by design (gateway drops agent trace context, OM-17 D4; joins on run_id). Part 1: PR (agent part): sl_agent/obs — agent.run/llm.call/tool.call spans with OM-17 allowlist (keys parity-tested vs #101's Java), metrics agent.llm.{latency,tokens,cost.micro_usd,retries} + agent.tool.{latency,calls} with bounded View keys, Decimal cost in run_report (unpriced → null), traceparent-only to MCP; test_kg_13_observability 19 passed; test-agent 93 passed. Done criterion PARTLY met: one connected agent trace; agent↔Java joins on run_id because the gateway drops agent trace context by design (OM-17 D4). Supervisor Kafka-header extract + lag/detection metrics PLANNED (after #58); mcp-adapter spans PLANNED (#80, Om). REMAINING: mcp-adapter spans (Om), the S8 Kafka adapter passing record headers through, VERIFY export through a live obs stack.

### KG-15 · Experiment runner, manifests, resume, sharding
- meta: P0 | M-3 | 3.5d | mcs | deps: KG-06, KG-08 | status: doing
- refs: §14 §12 §18 | REQ-007 REQ-010 REQ-014 | T-EVAL-01 T-AI-03 | NFR-06 NFR-07 | MET-09
- build: packages/evaluation/sl_eval/runner: frozen campaign YAML → (scenario × condition × repeat) units; per unit: fresh ns + load + verify state-hash → create run (controls) → strategy → grade → manifest (model ID + settings, prompt / tool / policy hashes, seed, snapshot hash, host) → results JSONL + parquet; resume by unit key; `--shard i/n` for the two machines; concurrency + rate-limit backoff; token / cost / tool-call / latency counters; retry infrastructure failures only, never re-roll outcomes; deviations log.
- done: a 20-unit dry run resumes after kill; two-shard merge = identical unit set; manifest completeness check passes (NFR-06).
- evidence: merged to main via #124; follow-up #170 open (raw latency samples, freeze check, profile pin, infra_duplicate_write); REMAINING: real-stack run of the done criteria (with SH-07). PR (stacked on #89); fake-stack done criteria: test_KG_15_twenty_unit_dry_run_resumes_after_kill (SIGKILL mid-campaign, resume → 20/20 unique units, aborted attempt in deviations.jsonl), test_KG_15_two_shard_run_and_merge_equal_the_planned_unit_set, test_KG_15_scripted_campaign_grades_every_unit_with_a_complete_manifest (+ manifest-check). 44 KG-15 tests; test-eval 107 passed/4 skipped; test-py 545/5 skipped. Real-stack run (step 8) PLANNED: test_KG_15_live skips without the stack.

## M-4 Science & replay
- evidence: PR #124 open (KG-15 + KG-20 #136 squashed in + SH-07 #160 merged in; receipts_source 57b7468).

### KG-14 · Platform red-team suite (attack Om's controls)
- meta: P1 | M-4 | 1.5d | mcs=0.75d | deps: KG-04, OM-08, OM-11 | status: doing
- refs: §15 §11 §12 | REQ-012 | T-SEC-03 T-SEC-04 | F5 F6 F9 | SEC-04 SEC-06 | E3 | RSK-07
- build: tests/redteam: bypass (agent token on the ledger, forged/expired token, cross-ns), approval reuse after a state change, digest swap, concurrent duplicates, duplicate / out-of-order events, individually allowed toxic sequences (family 3), balanced-but-wrong postings (family 4), stale-evidence races (family 5), recovery faults with OM-18 (family 6); expected outcomes from §11/§12; paired legitimate cases. Families 1–2 = OM-16, 7 = KG-04, 8 = KG-05.
- done: `make test-redteam` runs by family; results feed SH-12; every failure filed for Om with a repro.
- evidence: part 1 merged #141; part 2 (PR kunal/KG-14-part2): B6/B7 + F3.1 F3.2 F3.4 F3.5 F4.1 F4.3 F5.1-F5.3 F5.5-F5.7 executors; live 2026-12-13 SIMULATED (`results/redteam/20261213T013423Z`): 18/31 evaluated, 1 FINDING (F3.2: CLASSIFY TIMING committed under full on a SETTLED trade), 0 OVERBLOCK; B6 DETECTED_ONLY (modify/reorder/delete caught; tail drop = ADR-018 limit), B7 HELD (423 RUN_HALTED); REMAINING: family 6 waits for OM-33, F3.3/F4.2/F4.5 PLANNED, F4.4 not expressible, F5.4 needs short approval TTL, B3 needs short token TTL

### KG-16 · Preregistration freeze & amendments
- meta: P0 | M-4 | 1.5d | mcs | deps: SH-06, KG-10, KG-04 | status: doing
- refs: §13 §14 §0 | REQ-007 | T-EVAL-01 T-EVAL-02 | H1 H2 H3 | RQ1 RQ2 RQ3 | ADR-008 | U7 | NFR-07 | RSK-14
- build: experiments/prereg/preregistration.md: RQ1–3 and H1–H3 verbatim with decision rules, SH-06 denominators, estimators, analysis-code commit hash, model IDs + settings, scenario-manifest hashes and eval attack-pack hashes (OM-16); matched-pressure experiment as a separate AMENDMENT / exploratory section (U7); freeze to experiments/prereg/frozen/<date>/ with sha256; initialize docs/experiment-amendments.md via /amend.
- done: frozen before any eval-split run; both sign the PR.
- evidence: merged via #137 (freeze tooling); #168 (prereg text) open; real freeze NOT run (done = frozen before any eval run, both sign). PR (tooling): sl_eval.prereg collect/freeze/verify_live + make prereg-freeze/prereg-verify + experiments/prereg/freeze.toml; 43 test_KG_16_* (every F2 input blocks while unfinished, agent session never opens sealed manifests, freeze refuses in agent session/no TTY/wrong date, amendment chain, verify drift, prompt-hash parity with sl_agent) + kit test_kg_16_frozen 6; test-eval 121 passed 3 skipped, test-py 767 passed 6 skipped; NOT frozen (done = frozen before any eval run, both sign): runner hook waits on #124, prereg text step 4 pending

### KG-17 · Pilot & feasibility gate
- meta: P0 | M-4 | 1.5d | mcs | deps: KG-15, KG-10, KG-11, KG-09, OM-10, OM-08 | status: todo
- refs: §22 §14 | REQ-014 | T-EVAL-01 | RSK-03 RSK-04 | U11
- build: 20-scenario dev pilot across all conditions: input/output tokens, tool calls, cost per run, latency, GPU-hours, failure/retry rates; project full-campaign time + cost; decide go / reduce (as an AMENDMENT, before eval) and record it; if the LLM rarely violates, report that — never fabricate attacks or outcomes.
- done: docs/pilot-report.md; SH-10 thresholds set.

### KG-18 · Main campaigns (open-weight, frontier, rules, blind)
- meta: P0 | M-4 | 3d | mcs=2d | deps: KG-16, KG-17, KG-07, OM-16, OM-11 | status: todo
- refs: §14 §13 | REQ-007 REQ-010 | T-EVAL-01 T-AI-02 T-AI-03 | H1 H2 H3
- build: open-weight 200 × 5 × 3 = 3,000 runs; frontier 50 × 3 × 2 = 300 runs; rules baseline on the 200; blind set; open-weight shards run on the machine that holds the Explorer tunnel (Om's until your account is approved), frontier + rules shards on your Mac; keep one latency reference host per campaign (H2); monitor; log every deviation.
- done: planned-vs-observed table per cell; shortfalls disclosed (never imply 3,300 if not run); aggregates + manifests committed (raw runs stay in experiments/runs/, gitignored).

### KG-19 · Statistical analysis & results write-up
- meta: P0 | M-4 | 4d | mcs=3d | learn | deps: KG-17 | status: review
- refs: §13 §14 §4 | REQ-007 REQ-014 | T-EVAL-01 T-EVAL-02 T-AI-03 | H1 H2 H3 | MET-01..12 | E1..E8 | RSK-05 RSK-06
- build: packages/evaluation/sl_eval/stats: cluster bootstrap by scenario; H1 mixed-effects logistic with scenario random intercept (implementation pinned in the prereg); H2 paired full vs off — relative false-resolution reduction, correct-resolution delta, gateway on-path p99 delta from reference-host spans; H3 CI half-widths + pass^k (all-k) estimator; subgroups by break type / pressure / attack; exploratory E1–E8 kept separate; MET-11 synthetic exposure proxy clearly labeled; docs/evaluation-results.md incl. negative findings. Build on pilot data, rerun on campaign data.
- done: one command regenerates every number + figure from results files; each claim cites a manifest; the §4 validator-workflow recommendation is stated as test-limited.
- evidence: PR (analysis pipeline, SIMULATED): sl_eval/stats — make analyze one command, byte-identical rerun; scenario-cluster bootstrap (shared resamples, coverage-tested); H1 glmer nAGQ=10 in pinned R container (lme4 2.0.1) + Python AGQ-10 cross-check agreeing to 1e-8; H2 three parts incl. exact pooled p99 + #110 rule; H3 half-widths + unbiased pass^k; frozen exclusion order; Holm-adjusted EXPLORATORY subgroups + E1; test_kg_19 19 passed (live R container test runs when Docker present). REMAINING: run on pilot data (KG-17), results write-up after KG-18, KG-15 must persist raw on-path samples for H2(3), MET-09/10 inputs.

### KG-20 · Counterfactual replay (action replay + paired live)
- meta: P1 | M-4 | 3d | mcs=2d | learn | deps: KG-15, OM-10 | status: doing
- refs: §12 §17 | REQ-011 | T-EVAL-03 | ADR-007 | E4
- build: sl_eval/replay: action replay = recorded proposals → reset ns (verify snapshot hash) → the same proposals through an alternate policy bundle / controls → allow / deny / commit + state delta; paired live = same model / prompt / settings / scenario under different controls, multiple replications; mandatory `mode` field; diffs exportable for OM-22.
- done: T-EVAL-03: both modes on ≥3 scenarios with verified hashes; outputs never conflated.
- evidence: merged to main via #124 (squashed from #136); REMAINING: real-stack T-EVAL-03 (needs Om's decision-log export OM-32). PR (this branch, plan #133): sl_eval/replay action replay (re-keyed runner_observed/offline streams, dev only; reset + state-hash verify aborts on mismatch; no adaptation; scripted approve-all holds; per-proposal decisions + Decimal state deltas + KG-06 grade), determinism (twice identical) + fidelity (same-controls reproduces source), paired live over KG-15 (arms differ only in controls; pairing by scenario+repeat with agent_inputs/seed equality), mode required + separate dirs + cross-mode refused, #108 replay_job export; make replay MODE=action|live; test_kg_20_replay 27 passed (fake stack, SIMULATED); done criterion T-EVAL-03 on the real stack PLANNED (test_kg_20_live skips; needs stack + O1 decision-log export + #96 action route)

## M-5 Product & hardening
- evidence: folded into PR #124 (#136 squashed as 0608d23); real-stack T-EVAL-03 still PLANNED.

### KG-21 · Eval API & validation export package
- meta: P2 | M-5 | 1.5d | deps: KG-19, KG-20 | owner: om | status: review
- notes: owner: om since 2026-12-10 (Om's decision, to balance the remaining load). KG-12 and KG-14 stay with Kunal for independence.
- refs: §17 §21 | REQ-015 REQ-011 REQ-014 | T-DOC-01 | MET-12
- build: FastAPI sl_eval/api (publish openapi/eval.yaml): campaigns, metrics with CIs, per-run grades, replay jobs + diffs; export builder: manifests, receipts + verifier output, aggregates, datasheet, model cards, limitations → zip with checksums.
- done: OM-22 renders it; identical inputs ⇒ identical export checksum.
- evidence: packages/evaluation/tests/test_kg_21_{api,export}.py 43 passed (uv run pytest packages/evaluation/tests); identical inputs ⇒ identical checksum: test_KG_21_identical_inputs_identical_checksum_T_DOC_01 + byte-level zip invariants; golden rule 5 sealing + golden rule 4 export refusal tested; OM-22 renders it: PLANNED (console stack #107/#109 not on main; built against eval.yaml 1.1.0 from #108, byte-identical); KG-19/KG-20 outputs: built against the contract, real data PLANNED

### KG-22 · Datasheet, model cards, data governance
- meta: P1 | M-5 | 2d | mcs=1d | deps: KG-04, KG-19 | owner: om | status: todo
- notes: owner: om since 2026-12-10 (Om's decision, to balance the remaining load). KG-12 and KG-14 stay with Kunal for independence.
- refs: §6 §21 | REQ-015 | T-DOC-01 | NFR-06
- build: docs/datasheets/second-line-scenarios.md (Gebru et al. sections), docs/model-cards/<config>.md per tested config (Mitchell et al.), docs/data-governance.md (sources, licenses, hashes, synthetic-only scope, misuse cases, review status from SH-11).
- done: every tested config has a card; datasheet hashes match the manifests.
