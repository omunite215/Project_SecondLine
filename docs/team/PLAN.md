# Second-Line 2.0 — team plan (Om × Kunal)

Status: PROPOSED — confirm or edit in SH-01, then run `make board-check`. Spec index: `docs/spec/INDEX.md`. Boards: `OM.md` · `KUNAL.md` · `SHARED.md`. Coverage proof: `make board-check`; matrix + live effort: `make trace` → `TRACEABILITY.md` / `SUMMARY.md` (generated, not committed).

## 1. The split in one line
**Om** builds what AUTHORIZES, VALIDATES, COMMITS and RECORDS (below the tool boundary). **Kunal** builds what ACTS, GENERATES TRUTH, MEASURES and ANALYZES (above it). Shared: contracts, domain decisions, the vertical slice, report, demo.

## 2. Why this split
- **Independence (§0, RSK-10, RSK-11).** The agent builder never builds the controls that constrain it. Cross-checks: Om attacks the agent with held-out injection packs (OM-16) and reviews the grader (KG-06) and the monitor rules (KG-11); Kunal red-teams the controls (KG-14) and verifies receipts with independent code (KG-12). Residual risk: Kunal builds both agent and supervisor — mitigated by Om's review and freezing monitor rules before eval.
- **One main stack each.** Om: Java/Spring + TypeScript (+ the small Python MCP adapter). Kunal: Python. Contracts are the only shared code.
- **Hardware.** Kunal's Apple Silicon unified memory runs 7–14B local models for the agent loop; Om's RTX 3050 (4 GB VRAM) only fits ≤4B smoke models. **Experiment serving (AMENDED 2026-12-15, [ADR-023 revision](../adr/ADR-023-model-serving-stack.md), PROPOSED, om ☐ kunal ☐):** Explorer is down with no ETA and there is no hosted or Anthropic key, so the open-weight arm runs on **local Ollama on Kunal's Mac** (Apple M4, 16 GB; models pinned by served digest) and the **frontier arm is cut**. This supersedes the earlier rules "experiments run on Explorer vLLM / API, never on laptop GPUs; laptops stay smoke-only" (2026-10) and the hosted open-weight API proposal (Om, 2026-12-13). One confirmatory serving stack is fixed at the KG-16 freeze; any later switch (e.g. Explorer returns) is an AMENDMENT, never mid-campaign. The Mac shares 16 GB between the stack and Ollama (disclosed in KG-17 P5; H2(3) measures the gateway on-path span, so it is paired by design, and its variance is reported per arm). Feasibility (Mac-hours vs calendar) and the shortfall order are written in KG-10 PROTOCOL § Feasibility and KG-17 P9. Affects KG-10, KG-17, KG-18, SH-19.
- **Interview stories (§23).** Each person owns the components they'll be asked about; `learn` cards mark them.

## 3. Effort balance (generated — `make trace`)
<!-- BEGIN:summary -->
| person | own tasks | shared share | total | P0 | MCS (min. credible scope) | cards |
|---|---:|---:|---:|---:|---:|---:|
| Om | 59.5d | 11.8d | **71.2d** | 39.2d | 50.5d | 48 |
| Kunal | 48.0d | 12.0d | **60.0d** | 44.5d | 49.2d | 39 |

Balance gap: 15.8% of the larger load. Estimates = focused days without AI assistance; use them to compare load, not to schedule. Re-estimate after M-1.
<!-- END:summary -->

## 4. Interfaces — build against mocks, integrate at gates
Board `deps` = what you need to START. Integration lives in each card's `done`, so nobody waits idle.

| provider → consumer | artifact | mock until it's real |
|---|---|---|
| SH-02 → everyone | contracts v1 (schemas, errors, OpenAPI) | — |
| KG-03 → OM-04 | WorldBundle | packages/contracts/examples/world_bundle.min.json |
| OM-04 → KG-06 | ns export + state hash | examples/ns_export.min.json |
| OM-05 → OM-06 → KG-08 | gateway REST → MCP tools | Prism mock of openapi/gateway-tools.yaml · fake ToolClient |
| KG-06 scripted policies → OM-08…OM-11 | recorded action sequences | hand-written ProposedAction JSON |
| OM-12 + OM-13 → KG-11 | `:halt` endpoint + `ledger.events` | sample events JSONL · stub endpoint |
| OM-14 + SH-08 → KG-12 | receipt chain + test vectors | the vectors |
| OM-16 → KG-04 | attack packs | 2 placeholder payloads |
| OM-10 → KG-20 | policy bundle versions | — |
| KG-20 + KG-21 → OM-22 | replay + eval API | openapi/eval.yaml mock |

## 5. Milestone gates (demo each gate in the weekly sync)
| gate | exit evidence |
|---|---|
| M-0 | SH-01…06 accepted; contracts-v1.0.0 tagged; `make up PROFILES="core"` healthy on both machines; CI green |
| M-1 | dev split B1–B8 generates → loads → exports → grades; scripted oracle policy = 100% correct; property tests + balanced-but-wrong case exist; rules baseline graded on dev |
| M-2 | SH-07: a real LLM goes MCP → gateway → ledger on a B1 and a B7 case — graded and traced |
| M-3 | T-SEC-01/02/04/07, T-SWE-02/03, T-DOM-04 pass; receipt chain verifies (KG-12); supervisor halts a scripted toxic sequence; no dirty state after negative tests |
| M-4 | prereg frozen before any eval run; pilot gate recorded; campaigns complete or honestly truncated; H1–H3 analyzed with CIs; both replay modes shown with verified hashes |
| M-5 | console core, chaos + load results, datasheet + model cards, demo from a clean clone, report; SH-18 audit |

## 6. Phase plan (sequencing, not dates)
Each phase ≈ one week of solid part-time work each. Estimates are unassisted focused days: Claude Code speeds up implementation-heavy cards (~1.5–2×), not integration, debugging or campaign wall-clock. Rough fit at ~4 focused days/week each: **full scope ≥ 8–10 weeks; MCS ≥ 6–7 weeks.** If Module 7 is closer, apply §7 now and tell the instructor in week 1 — never shrink the experiment silently.

| phase | Om | Kunal | gate |
|---|---|---|---|
| 1 | SH-01/02/03/05, OM-01, OM-25, OM-02 | SH-01/02/04/06, KG-01, KG-02 | M-0 |
| 2 | OM-03, OM-04 | KG-03, KG-05, KG-04 (start) | |
| 3 | OM-04 (finish), OM-05, OM-06 | KG-04, KG-06, KG-07 | M-1 |
| 4 | OM-05/06 (finish), OM-07, OM-08, SH-19 | KG-08, KG-09, KG-10, SH-07, SH-19 | M-2 |
| 5 | OM-08, OM-09, OM-10, OM-11, SH-20 (scan corpus) | KG-11, KG-13, KG-15, KG-12, SH-20 (renderer) | |
| 6 | OM-12, OM-13, OM-14, OM-15, OM-16, SH-20 (generator + OCR gate) | KG-15, KG-16, KG-17, KG-14 | M-3 + pilot gate |
| 7 | OM-17, OM-18, OM-20, OM-21 + campaign shard 2/2 | KG-18 (+ SH-20 image arm), KG-20, KG-19 (start) | |
| 8 | OM-19, OM-22, OM-23, OM-24, SH-16/17 | KG-19, KG-21, KG-22, SH-13, SH-15 | M-5 + SH-18 |

## 7. Minimum credible scope (MCS) & cut order (§20)
MCS = cards tagged `mcs` (`mcs=Xd` = reduced scope); totals in §3. Cut in this order:
1. **Console extras + load scale:** OM-22 → static result pages; OM-19 → 10 concurrent runs; OM-21 → approvals + run trace only.
2. **Image-evidence agent arm (SH-20, exploratory):** drop the agent image-arm runs. The scan generator, OCR gate and generator evaluation stay, because they are a committed course deliverable.
3. **Crypto anchors + broad chaos:** OM-14 → unsigned chain + checkpoints; OM-18 → four key faults; OM-17 → Jaeger only; KG-14 → bypass, race, toxic sequence.
4. **Commercial-model expansion:** shrink or drop the frontier arm (300 runs) and disclose it; drop KG-21 (console reads result files); fewer paired-live replications in KG-20.

**2026-12-16 cuts (Om, to finish sooner; pre-freeze, so no AMENDMENT):** KG-10 → local Ollama arm only (Explorer vLLM, frontier arm and bake-off cut; ADR-023 revision); SH-19 cut (Explorer not needed); KG-21 cut (step 4); SH-14 closed as a process card; SH-17 → README + claim audit (no case study); KG-22 → one-page datasheet + one model card. SH-20 stays (protected course deliverable).
**Protected:** image generator + OCR gate + GAN-vs-VAE evaluation (SH-20, course deliverable) · correct financial model (OM-03/04/08) · real tool-using LLM (OM-05/06, KG-08/09/10) · pre-commit safety (OM-07…11) · independent grading (KG-06) · core 3-condition experiment (OM-13, KG-11, KG-15…19) · honest evidence (SH-15/16/18).
**Experiment shortfall rule:** decide in KG-17, before any eval run, as an AMENDMENT. Cut the frontier arm before cutting repeats — H3 needs 5 repeats per scenario. **2026-12-15:** the frontier arm is cut (ADR-023 revision); the next steps are fixed in advance in KG-17 P9 (scenarios before repeats, never arms).

## 8. Collaboration protocol
- **Om owns CI/CD and approves + merges every PR** (ruleset on main: PR + 1 approval + code-owner review + required checks). Kunal opens PRs with `/open-pr` and never merges; Om reviews with `/review-pr <n>` within 24 h.
- Om's own PRs: green CI + Kunal's approval (independence of controls), then Om merges. No ruleset bypass on `main`; only Om can merge (`merge-gate`). Details + break-glass: docs/setup/GITHUB.md (OM-25).
- Branch `<owner>/<TASK-ID>-slug`; Conventional Commits with the task ID; small PRs.
- Skills gate GREEN before any card (`make skills-check`); task skills are re-checked when a card goes `doing`.
- Contracts change only through a PR both approve + `/handoff` + `make codegen`.
- ADR before any trust-boundary change (`/adr`); registered-design changes only through `/amend`.
- Weekly 30-minute sync (demo the slice, walk the boards, unblock interfaces); `/standup` on other days.
- One Claude Code task per session; `/clear` between tasks.

## 9. Machine roles
| | Om — Vivobook Pro 15 (Windows 11 + WSL2) | Kunal — MacBook Air (Apple M4, 16 GB) |
|---|---|---|
| daily dev | Java/Spring, console, infra inside WSL2 (≤10 GB) | Python natively; agent loop with a local model |
| local LLM | ≤4B smoke model (4 GB VRAM) | 7–14B via Ollama/Metal, by RAM tier |
| stack | compose profiles, never all at once | full stack if ≥18 GB, else profiles |
| campaigns | open-weight shards while you hold the tunnel | frontier + rules shards; reference latency host when you hold the tunnel |
| Explorer HPC | account holder; runs `make hpc-*` | requests an account (SH-19); owns the vLLM config + model choice |
| GitHub | admin: rulesets, secrets, CI, merges | write: branches + PRs |

## 10. Calendar (fill in during SH-01)
| item | value |
|---|---|
| Module 7 final submission | 2026-12-13 |
| Weekly sync slot | async on PRs + boards (no fixed slot) |
| M-0 … M-5 target dates | superseded: every gate's evidence is due by the 2026-12-13 submission |
| Kunal's Mac chip / unified memory | Apple M4 / 16 GB |
| Kunal's GitHub handle | @kunalgupta06 (Write, added 2026-10-24) |
| Kunal's Explorer account status | approved ☑ |
| Explorer HPC status | **DOWN since 2026-12-13, no ETA**: no `make hpc-*`. Open-weight arm → **local Ollama on Kunal's Mac**, frontier arm cut (ADR-023 revision 2026-12-15, PROPOSED, om ☐ kunal ☐); the hosted-API proposal is superseded |
| Campaign calendar (G9) | **168 Mac-hours** (7 days × 24 h on the Mac) for the 3,000 open-weight runs; G9 needs ≥ 30% slack, so ≤ 117.6 projected. PROPOSED 2026-12-15 (Claude, for Kunal); Kunal confirms or changes it before the KG-16 freeze |
