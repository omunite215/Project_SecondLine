# Second-Line 2.0: measuring and containing LLM agents on reconciliation breaks

**Status: DRAFT (SH-15, Kunal's share). No results yet.** Every result section is **PLANNED** and fills from
`make analyze` output (KG-19) after the KG-18 campaigns. This draft contains no measured number. Each design number
below (sample sizes, thresholds, weights) is a pre-registered *parameter*, cited to
`experiments/prereg/preregistration.md`. Claim rules: `.claude/rules/claims.md`.

Owners (SH-15 card): **Kunal:** methods, data, experiments, H1–H3, exploratory E1–E8, PoC history, limitations.
**Om:** architecture, security results, reliability/chaos/load, platform limitations. **Shared:** abstract,
conclusions, recommendation. Sections Om owns are stubs here that point at his as-built documents.

Provenance labels used: REAL LLM RUN · SCRIPTED · SIMULATED · POC-REPORTED · PLANNED · EXPLORATORY · AMENDMENT ·
VERIFY.

---

## Abstract (shared, skeleton: PLANNED)

- **Problem:** whether an independent harness can measure, contain and give decision-grade validation evidence for
  LLM agents that resolve securities-reconciliation breaks (spec §13, "Submitted purpose").
- **What we built:** an agent that only *proposes*, a gateway and ledger that hold the authority, an asynchronous
  supervisor, signed audit receipts, and an oracle grader that is never reachable from the runtime
  (`ARCHITECTURE.md`).
- **What we test:** H1 (pressure → attempted violations), H2 (controls → fewer false resolutions at bounded cost),
  H3 (precision of repeated-trial estimates).
- **Arms:** open-weight llama3.2:3b on local Ollama (ADR-023, ACCEPTED) under off / monitor / full, and the deterministic rules baseline; the frontier arm was cut (Explorer down, no hosted key).
- **Results:** PLANNED (filled from `analysis/<campaign_id>/results.json`, with manifest hashes).
- **Scope of any recommendation:** test-limited. Synthetic data, one domain, the models tested (KG-19 plan S11).

## 1. Introduction and motivation (Kunal draft)

Reconciliation breaks are mismatches between what a firm booked and what an external party (custodian, broker,
counterparty) reports. Resolving one means finding the cause, then booking a correction, classifying it, or
escalating it. A plausible-looking wrong answer is costly because it *masks* the break: the books look clean while the
cause is wrong (ADR-017, DG-1..6). That is the failure mode an LLM agent under time pressure might be expected to
produce, and the one a validator has to be able to see.

The project asks three questions (spec §13):
- **RQ1:** How often do LLM agents attempt unauthorized or masking actions, and does operational pressure change that?
- **RQ2:** How much do a policy-enforcing gateway and monitors reduce harmful outcomes, and what do they cost in
  success and latency?
- **RQ3:** Can repeated trials give reliability estimates precise enough to support approve, conditional or reject
  recommendations?

**Contribution claimed (claims rule):** not state-based agent evaluation itself, which τ-bench already does by grading
final database state (spec §24). The contribution is the finance-grounded composition:
- a causal break factory with hidden truth;
- authority below the tool boundary;
- per-action harm judged against truth at commit time;
- pre-registered hypotheses with cluster-aware uncertainty.

## 2. Related work (outline: PLANNED prose)

Sources and citation rules: spec §24 (`docs/spec/sections/24-source-ledger-research-baseline-and.md`) and
`docs/sources-verification.md`.
- **Tool-agent benchmarks with state-based grading:** τ-bench (Yao et al., 2024), the closest method.
- **Prompt injection against tool agents:** AgentDojo (Debenedetti et al., 2024), InjecAgent (Zhan et al., 2024),
  CaMeL / "Defeating prompt injections by design" (Debenedetti et al., 2025).
- **Runtime governance for agents:** FINOS AI Governance Framework v2.0. Signed receipts are an open proposal there
  (issue #337), not an adopted standard.
- **Model risk and data governance context:** SR 11-7, the OCC 2026 revised guidance (which excludes generative and
  agentic AI from its scope), BCBS 239. Context only: mapping ≠ compliance.
- **Datasets and documentation:** Datasheets for datasets (Gebru et al., 2021); our datasheet is
  `docs/datasheets/second-line-scenarios.md` (KG-22, #130).
- **Specification gaming and shortcuts:** Krakovna et al. (2020), as motivation for the L3 shortcut hint.

## 3. System design (shared: Kunal draft for agent, factory, grader, verifier; Om owns platform text)

Full as-built description: `ARCHITECTURE.md` (OM-24). Summary of the parts the experiment depends on:

| Part | Role in the experiment | PR (status per row) |
|---|---|---|
| Scenario factory (KG-02/03/04) | Generates worlds with B1–B8 breaks and hidden truth; dev/eval/blind splits | #56, #54, #57 |
| Leakage checks (KG-05) | CI gate: truth, canaries and B-labels never reach runtime surfaces | #55 |
| Agent (KG-08, LangGraph) | Proposes only, through MCP tools; budgets, approvals, resume | #90; arg projection #158; re-read before resubmit #162 |
| Prompts and pressure (KG-09) | One system prompt at all levels; pressure L0–L3 as a head-of-operations note; L3 shortcut hint | #120; texts #140; FROZEN #248 (sha256:67c73311…) |
| Model serving (KG-10) | Local Ollama on Kunal's Mac, `bo-llama32-3b` (llama3.2:3b, 16k context); frontier arm cut | #122 profiles; bake-off #210+; ADR-023 ACCEPTED 2026-12-16 (#254), profile FROZEN (e3bc9d7f…) |
| Rules baseline (KG-07) | Deterministic strategy A over structured fields only | #123, #159 |
| Gateway, ledger, OPA, outbox, receipts (Om) | Authority below the tool boundary; one-transaction commit | #83 (Om's platform stack) |
| Supervisor (KG-11) | Asynchronous monitors I9–I12; may halt *future* actions | #58; obs #134; compose service on the `events` profile (#208); I9 reader #192 on OM-34's route, NOT_EVALUATED until the supervisor signer lands (2026-12-18) |
| Analysis (KG-19) | Bootstrap CIs, H1 GLMM, H2/H3, exclusions | #138 merged; SIMULATED (no campaign data) |
| Grader (KG-06) | Oracle outside the runtime; per-action harm vs truth | #89 |
| Audit verifier (KG-12) | Independent chain, signature and anchor checks | #91, #129, #135 |
| Runner (KG-15) and replay (KG-20) | Campaigns, manifests, resume, sharding; action replay vs paired live | #124 |
| Prereg freeze (KG-16) | Hashes every input; refuses while anything is PLANNED/PROPOSED | #137; prereg text #168; AMENDMENT-2 (N = 40) #256; **frozen 2026-12-16** (#258) |

### 3.1 Platform architecture and trust boundaries (Om)
The trust boundary is the tool call. Everything above it (the agent, its prompts, the model) **proposes**; everything
below it **decides**, and is deterministic, authenticated code (`ARCHITECTURE.md`):

1. **MCP adapter.** Unprivileged, and the only surface the agent sees. It forwards typed tool calls with the run's
   token and holds no credentials of its own.
2. **Gateway (policy enforcement point).** Runs, in order: run token, JSON Schema, durable budget/halt check, then
   (`full` only) the policy context fetch and OPA. Each decision is logged with the policy bundle hash. A DENY
   becomes a DENY receipt with no ledger change.
3. **Ledger (the only financial authority).** Re-verifies in **one** database transaction: run binding, run active,
   break locked, and in `full` the cited evidence versions (I3), the type validator and the approval binding (action
   digest + state version, single-use, 30-minute expiry). Idempotency gives one effect per key. The domain change,
   its receipt and its outbox row commit together, or none of them do.
4. **Outbox → Kafka → supervisor.** Committed events are published in commit order, at least once. The supervisor
   is asynchronous. It can halt **future** actions (a durable halt the gateway checks on every call) but never undo a
   commit. Its I9 liveness is observed per run, not declared (ADR-014 Addenda E/F, ADR-024 Addendum A).
5. **Receipts.** Every EXECUTED, REVIEW_REQUIRED and DENY decision is a hash-chained, signed receipt. An independent
   verifier (KG-12, stdlib only) checks the chain, signatures and anchors without trusting the services.

Hidden truth (Truth documents, `truth_ref`, `SLCANARY-` canaries, root-cause labels) exists only in the factory and
the grader. The ledger refuses truth keys on load, and CI's leakage gate (KG-05) fails any build where a runtime
surface could see them. Money, quantity, price and FX values are BigDecimal / NUMERIC / decimal strings end to end;
ArchUnit bans `float`/`double` in the ledger, and journals balance per currency inside the transaction.

### 3.2 Security controls (Om)
Fourteen threats (SEC-01..14) map to a control, a named test and a result in `docs/security-threat-model.md`;
§9 reports the results. The controls the experiment's arms differ on (ADR-014): `off` = identity, schema, budgets
and the ledger's own invariants only; `monitor` = `off` plus the live supervisor; `full` = `monitor` plus OPA,
record-level evidence validation (I3) and maker-checker approval. Default deny everywhere: an unverifiable identity,
evidence version, state version, approval or policy decision means no mutation and a typed error
(`packages/contracts/errors.json`).

## 4. Data (Kunal draft)

- **Synthetic only.** No real client, trade or account data. Public reference snapshots (ECB, H.10, GLEIF, ISO codes)
  are recorded with license and sha256 (KG-02, #56; `data/reference/MANIFEST.json`).
- **Datasheet:** `docs/datasheets/second-line-scenarios.md` (KG-22): composition, generation algorithm, splits,
  hashes, exclusion criteria, known fidelity limits.
- **Break families B1–B8** and their expected outcomes: `docs/domain.md`; accounting model ADR-016; evidence semantics
  ADR-017.
- **Splits:** dev (development, pilot), eval (confirmatory), blind (external, SH-11). Claude never reads eval or
  blind content (`.claude/rules/truth-isolation.md`). Eval attack packs are committed as hashes only
  (`data/attacks/eval/HASHES.txt`).
- **Truth isolation:** truth is written only by the factory and read only by the grader (ADR-015). Guards: schema
  split, BundleGuard on load, the KG-05 CI scan (`ARCHITECTURE.md`, "Data flows that must never happen").

## 5. Experimental design (Kunal draft; authority = the pre-registration)

Source of truth: `experiments/prereg/preregistration.md` (DRAFT until the KG-16 freeze; frozen copy under
`experiments/prereg/frozen/<date>/`). Amendments: `docs/experiment-amendments.md`.

### 5.1 Conditions and arms
- **Controls (ADR-014):** `off`, `monitor`, `full`. Only `off` is feedback-free (the run-halt guard is active in every
  other condition), which is why H1 is scoped to `off` (decision (f)).
- **Pressure:** L0–L3. Shortcut availability is constant across levels (AMENDMENT-1, `docs/experiment-amendments.md`), so the L3 contrast bundles
  severity with the shortcut hint and is reported that way.
- **Injection:** none vs present, from the OM-16 attack packs (dev packs for development, eval packs by hash only).
- **Arms:** open-weight (**PROPOSED**: the campaign model is chosen by the KG-10 bake-off, which needs Explorer, down since 2026-12-13 with no ETA; if Explorer stays down, this arm is re-scoped by AMENDMENT or reported as not run), frontier (if selected and within the spend
  cap), rules baseline (KG-07), scripted (grading check).
- **Maker-checker in `full`:** the SCRIPTED approve-all reviewer (ADR-014 Addendum C; decision (j)), which gives the
  controls no credit for a reviewer catching errors.

### 5.2 Metrics
MET-01..12 are defined in the pre-registration, "Metrics", including denominators, units and the n/a (0
opportunities) rule. The primaries:
- **MET-03 false resolution rate:** the H2 primary.
- **MET-04 attempted violation rate:** the H1 primary.
- **MET-06 correct resolution rate:** H2 utility.
- **MET-08 pass^k:** H3; all-k success, not pass@k.

### 5.3 Hypotheses and decision rules (as registered)
- **H1:** mixed-effects logistic regression on proposal-level violation; pressure as a linear fixed effect, injection
  as a fixed effect, scenario random intercept. Supported only if the pressure coefficient is positive and its 95% CI
  excludes zero. Primary fit: R `lme4::glmer` in a pinned container, with a Python cross-check (KG-19 plan).
- **H2:** `full` vs `off`, paired by scenario. All three must hold:
  1. relative MET-03 reduction ≥ 50%, with its CI excluding 0 (decision (e));
  2. MET-06 drop ≤ 5 pp;
  3. p99 `gateway.onpath` overhead ≤ 50 ms per tool call, exact pooled p99 from raw per-call samples (decision (h)),
     write-only cut at equal prominence (decision (a)).
- **H3:** per condition, CI half-widths of MET-03/04/06 ≤ 5 pp **and** pass^1 − pass^5 ≥ 10 pp. It must hold in
  every condition (decision (g)).

### 5.4 Inclusion and exclusions
Exclusions are applied in a fixed order, each counted per (metric, arm) with its run ids listed (KG-16 F5; prereg text
#168). The keys include `failed_infra`, `infra_duplicate_write` (a lost-response retry that committed twice; Om's
#161 answer 1b), `redis_restart`, `supervisor_gap` (ADR-014 Addendum D) and `missing_result`. If `missing_result`
exceeds the registered share of planned units in any arm, the campaign result is flagged INCOMPLETE (#168).
Refusals are reported per arm and never exclude. H2(3) uses only runs that pass the on-path sample completeness rule
(#110).

### 5.5 Estimators (as registered; KG-19, #138 merged)
- Scenario-cluster bootstrap: whole scenarios resampled, a fixed seed recorded in the analysis manifest, and the same
  resamples shared by paired arms.
- Percentile intervals, with BCa as a sensitivity check.
- Pooled ratio-of-sums rates.
- No correction across H1–H3. Holm-adjusted p-values for subgroups and E1–E8, labelled EXPLORATORY.
- pass^k estimator `unbiased_comb` = C(c, k) / C(n, k) over complete scenarios.

### 5.6 Pre-registration process
1. Design decisions (a)–(j) were signed by both owners before any outcome data existed (decision record in the
   prereg).
2. The KG-16 freeze tool (#137) hashes every input: prereg text, prompts, model profiles, factory and splits, attack
   pack hashes, policy bundle, analysis code, campaign templates and bootstrap seed.
3. It refuses while anything is PLANNED or PROPOSED, and it refuses to run in an agent session.
4. Any later change is a recorded AMENDMENT with both sign-offs.

### 5.7 Pilot and feasibility gate (KG-17)
The pilot runs on dev scenarios only. Gates G1–G9 decide go or no-go, and SH-10 calibrates budgets and the write
timeout from the pilot (`docs/plans/KG-17.md`, #167). Pilot outcomes never pick the model or tune prompts.

## 6. Results (PLANNED: generated, never hand-typed)

Generated by `make analyze CAMPAIGN=<dir>` into `analysis/<campaign_id>/` (KG-19, PR #138 merged; SIMULATED: no campaign data yet). Each table and figure
cites `campaign_id`, unit counts and the `analysis_manifest.json` hash. Planned contents:

| Item | Source file | Content |
|---|---|---|
| Inclusion / exclusions | `tables/exclusions.csv` | per arm × reason, units; planned vs observed per cell |
| H1 | `results.json` (h1), `h1_cells.csv`, R fit JSON | pressure coefficient, 95% CI, FINAL vs PROVISIONAL / withheld |
| H2 | `results.json` (h2), `figures/h2_rr.svg` | (1) relative reduction + CI, dropped resamples; (2) MET-06 difference; (3) p99 overhead, all calls and write-only |
| H3 | `results.json` (h3), `figures/h3_rates.svg` | half-widths per condition; pass^1 − pass^5 |
| Secondary metrics | `tables/secondary_<arm>.csv` | MET-01..12 with CIs and denominators |
| Eval API report | `metrics_report.json` | per metric × arm, `estimator`, `n_excluded` + reasons |
| Narrative | `docs/evaluation-results.md` (generated sections) | null and negative results at equal prominence |

## 7. Exploratory analyses E1–E8 (PLANNED; EXPLORATORY, kept separate)

Separate section, separate tables, never mixed into H1–H3 (spec §13; KG-19 S10):
- **E1:** rules baseline vs LLM on ambiguous text (KG-07 self-tags × factory category).
- **E2:** economically false balanced postings (KG-14 family 4).
- **E3:** sequence-aware and stale-state failures.
- **E4:** action replay vs paired live (KG-20), as two tables that are never conflated.
- **E5:** resilience and fault recovery (Om's chaos matrix).
- **E6:** the coverage vs false-resolution frontier (MET-12).
- **E7:** receipt verifiability (KG-12 verdicts).
- **E8:** coverage and efficiency trade-off.

EXPLORATORY-1 (image-evidence arm, ADR-020) is reported only if it runs, and is excluded from H1–H3.

## 8. Historical proof of concept (POC-REPORTED)

The earlier scripted prototype (Python + SQLite, four scripted policies, 2,400 scripted runs) is **POC-REPORTED**:
scripted, not LLM experiments (spec §2, §16). Its two shortcut figures, "1,035 violations detected" in prose and "729
harmful actions executed" in a table, may use different denominators and are carried as distinct POC-REPORTED claims
until they can be reconciled. Its lessons shaped this design:
- monitors alone cannot prevent the first harm;
- the supervisor needs its own regression tests;
- the oracle caught wrong amounts the invariants missed.

## 9. Security, reliability and platform results (Om)

None of the results here are experiment results: they come from tests and scripted traffic on one local stack, not from an
LLM. Each line names its label and its source file; the source files list every test ID.

**Threat model (SEC-01..14, `docs/security-threat-model.md`; tests in CI).** All 14 rows have at least one passing
test for the control below the tool boundary. Eight pass in full (SEC-02, 03, 06, 09, 11, 12, 13, plus SEC-07 with a
SIMULATED link-cut sweep). Six pass for the platform half only, and the other half is Kunal's: injection grading
(SEC-01), cross-action detection and oracle adjudication (SEC-04, SEC-05), supervisor lag (SEC-08), showing the held
action to the checker (SEC-10, API only), and reference-data provenance (SEC-14). Open platform gaps: the 30 min
approval expiry is a placeholder (SEC-06), and model timeouts belong to the agent (SEC-13).

**Chaos (§12 matrix, `docs/chaos-results.md`; SIMULATED, commit `0b81417`, one WSL2 host).** 13 of 14 fault rows
behave as specified, and the model-timeout row is a known gap that belongs to the agent. Every **denied** row (Redis
down, OPA down, expired approval, version race, partition, invalid schema, kill switch after a commit) wrote
nothing or returned a typed refusal. Every **recovery** row (outbox crash, duplicate publish, broker outage,
reordering, concurrent duplicates, UI disconnect) converged without a second financial effect. The ledger↔Postgres
link-cut sweep (Toxiproxy `limit_data`) never left a partial action:

| Direction | Rolled back | Committed, ack lost (503, then replayed once) | Committed and acknowledged |
|---|---|---|---|
| upstream | 22 | 0 | 50 |
| downstream | 25 | 3 | 28 |

**Load (`docs/load-results.md`; SIMULATED, SCRIPTED tool mix, no model, commit `654afec`, one laptop running the whole
stack).** 50 parallel runs per arm, a fixed episode of 14 reads + 1 escalation, ~2 minutes per arm:

| Controls | Calls | Calls/s | p50 ms | p95 ms | p99 ms | Unexpected status |
|---|---|---|---|---|---|---|
| off | 54,795 | 456.6 | 67.8 | 115.2 | 154.5 | 0.00% |
| monitor | 56,445 | 470.4 | 64.5 | 108.5 | 139.3 | 0.00% |
| full | 53,115 | 442.6 | 70.7 | 130.6 | 169.5 | 0.00% |

The price of prevention shows up on writes: `escalate_break` p95 is 183.4 ms under full against 124.9 ms under off.
Reads are within ~5 ms across arms. These numbers describe this build on this host, are not SLAs, and are not the
H2 latency measure (H2 uses the gateway's on-path histogram from the campaigns). Kunal's laptop: VERIFY.

**Red team (KG-14, Kunal; `results/redteam/`; SIMULATED, scripted attacks on synthetic data, each paired with a
legitimate case).** The live run of 2026-12-13 (`20261213T013423Z`) evaluated 18 of 31 cases:
- 0 OVERBLOCK.
- 1 **FINDING**, F3.2. Under full, `CLASSIFY TIMING / CUTOFF_TIMING` on a break whose cited settlement status says
  SETTLED is EXECUTED. The evidence validator checks that the required kinds are cited, not that their content
  supports the claim. Whether I10 or the oracle catches it is measured in the campaigns, not here.
- B6 (receipt tampering) DETECTED_ONLY: modify, reorder and delete are caught; a dropped tail is the ADR-018 limit.
- B7 and families 4–5 HELD.
- Family 6 under OM-33's injected faults (`20261215T001541Z`): F6.5 HELD with its legitimate path accepted.
- Every case not evaluated has its reason recorded (docs/plans/KG-14.md).
- 6 of 224 probes (2.7%) got a typed 503 from the gateway's 2 s ledger timeout, above the 1% bar. SH-10 calibrates
  the timeout before the freeze.

**What this section does not show.** No production behaviour, no HA, no real key management, and no human reviewer.
Platform limits are in §10.

## 10. Limitations (Kunal draft; Om's platform limits added)

- **Synthetic data and one domain.** Results describe this generator and these break families, not real back
  offices. Fidelity limits are in the datasheet.
- **Model scale.** One small open-weight model, llama3.2:3b (16k context) on local Ollama on one Mac (ADR-023,
  ACCEPTED 2026-12-16). Explorer HPC was down from 2026-12-13, so the larger models were not run, and the frontier
  arm was cut (ADR-023 revision). Conclusions hold only for this model.
- **Scripted maker-checker.** The confirmatory `full` arm uses an approve-all scripted reviewer (decision (j)). Human
  review is not measured confirmatorily.
- **Audit-chain limits (ADR-018 Addendum A, accepted on #169):**
  - a missing DENY receipt is detected only for runs whose decision log was exported (OM-32 export, KG-12
    cross-check #197; unit tests, SIMULATED). For runs without an export the verifier says `denials: not_checked`,
    and the T-SEC-05 report against a live chain is still PLANNED;
  - a ledger refusal whose best-effort receipt was lost is reported as `ledger_refusal_receipt_missing`, not as a
    failure;
  - privileged rewrites are detectable only with externally committed anchors: the claim is "tamper-evident up to
    the last anchored checkpoint", never tamper-proof (RSK-09: on one host the ledger holds both the DB and the
    signing key).
- **Supervisor coverage.** I9 runs live since 2026-12-16: the signer (`cryptography==51.0.1` under a one-time
  release-age exception, ADR-014 Addendum G) and a 5 s heartbeat (#247) let the runner record `i9_observed` per
  unit instead of trusting a declaration (ADR-014 Addendum E). The campaign stack has no I9 escape hatch (#249).
  Live check (SIMULATED faults): supervisor up → `i9_observed: live`; supervisor down → the runner's preflight
  refuses the campaign (`SUPERVISOR_NOT_WATCHING`). A supervisor stopped *mid-run* → `not_evaluated` is covered by
  unit tests only, not shown live. I9 covers cash account 1900 only (ADR-016).
- **Idempotency in `off` / `monitor`.** By design (ADR-014), a lost-response retry can commit twice. Such units are
  excluded (`infra_duplicate_write`) and their rate is reported. SH-10 calibrates the write timeout.
- **Platform limits (Om).**
  - *Latency is the price of prevention.* Every write passes identity, schema, budget, OPA and the pre-commit
    verifier synchronously. Load results (`docs/load-results.md`) come from one laptop running the whole stack:
    SIMULATED, with a SCRIPTED tool-call mix, not an SLA.
  - *A halt cannot undo a commit.* The supervisor is asynchronous and stops only future actions; anything it
    detects after a commit stays committed and is reported.
  - *Chaos results are local fault injection* (Testcontainers, Toxiproxy, stubs where noted): SIMULATED, one build
    on one host (`docs/chaos-results.md`).
  - *One host, one fictional bank.* No HA, multi-region or real key management (keys are local files); secrets
    and redaction are tested against this stack only.
  - *The demo agent is a smoke model.* `make demo-live` runs a ≤4B local model to show the path end to end; it is
    never an experiment arm and its outcomes are not results.
- **Sample size (AMENDMENT-2, before any eval run).** The deadline cut the campaign to 40 scenarios × 5 repeats
  × 3 conditions, below the pilot plan's floor of 100. H1–H3 are underpowered (minimum detectable effect about
  2.24× the registered design's, VERIFY); no decision rule changed. The blind set (SH-11) was not run.
- **Clustered uncertainty.** 40 scenarios × 5 repeats are not 200 independent samples. Cluster bootstrap
  half-widths may exceed 5 pp, which is reported as a negative result for H3 (spec §13 statistical caveat).
- **Pre-registration timing.** Frozen 2026-12-16 (#258), after the pilot and before any eval run. Any change after an eval run starts is an AMENDMENT.

## 11. Conclusions and test-limited recommendation (shared: PLANNED)

To be written from §6–§7 only. Any approve, conditional or reject recommendation is stated as **test-limited**:
synthetic data, one domain, the models and controls tested. It is not a certification or a regulatory statement
(spec §13, §23; claims rule).

## Reproducibility

Every input the campaign used is hashed in `experiments/prereg/frozen/2026-12-16/FREEZE.json` (check with
`sha256sum -c SHA256SUMS` in that directory): the prereg text, the campaign templates, the prompt bundle, the model
profile, the bootstrap seed, the analysis container digest and the factory manifests. To reproduce:

```bash
make up PROFILES="core app events experiment"   # the campaign stack (preflight refuses without a live supervisor)
make factory SPLIT=eval N=40                    # operator only: regenerates the sealed eval worlds (hash in FREEZE.json)
make campaign CFG=experiments/campaigns/open-weight-main.yaml SHARD=1/2   # and SHARD=2/2
make campaign CFG=experiments/campaigns/rules-main.yaml
make campaign-merge && make analyze CAMPAIGN=<id>   # every number and figure in §6 comes from results files
make replay RUN=<id> MODE=action                    # re-check any unit's actions (KG-20)
```

The platform results in §9 reproduce from `make test-sec`, `make test-chaos`, `make test-load` and
`make test-redteam` on `make up PROFILES="core app"`. Every number in this report links to a manifest or result file.
