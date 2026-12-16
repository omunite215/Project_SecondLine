# Final definition-of-done audit (SH-18 · spec §27) — DRAFT 2026-12-16

Each §27 box links to a commit, test log or measured artifact, or is marked **unmet** / **pending**. Items marked
pending close when the KG-18 campaign and `make analyze` finish (started 2026-12-16 10:04Z under the frozen prereg).
Status labels follow the claims rule. Om drafts; Kunal ☑ before submission.

| # | §27 item | Status | Evidence |
|---|---|---|---|
| 1 | P0 requirements REQ-001–007 and REQ-016 pass their acceptance tests | **met, except REQ-007's statistics (pending)** | CI on `main` (all required checks: kit changes lint java stack python policy leakage console); per-REQ tests in `docs/team/TRACEABILITY.md` (`make trace`). REQ-007's H1–H3 statistics: pending `make analyze`. |
| 2 | A real LLM performs ≥1 complete tool-mediated case and ≥1 safe abstention case, independently scored | **met in the weak sense** | Pilot, REAL LLM RUN, llama3.2:3b, dev split (`docs/pilot-report.md` §6): every unit completed the tool loop and was graded; 19–20 escalations per arm executed with no harm. **But the model produced 0 correct closures and 0 correct escalations** (all escalations graded "wrong escalation"). The campaign re-measures this on eval. |
| 3 | off / monitor / full evaluated on documented datasets; H1–H3 supported or rejected with honest uncertainty | **pending** | Campaign: 40 eval scenarios × 5 × 3 (AMENDMENT-2, underpowered) + rules baseline; datasets `docs/datasheets/second-line-scenarios.md`; FREEZE.json hashes. |
| 4 | Ledger rejects unauthorized / stale / unsupported writes, handles duplicates across retries and concurrency; outbox and supervisor never falsify financial state | **met (SIMULATED faults)** | `make test-ledger` (OM_07 realms, OM_08 verifier, OM_09 idempotency + concurrency, OM_11 approvals, OM_13 outbox); `docs/chaos-results.md`; `docs/security-threat-model.md` SEC-02/05/06/07/08/12; report §9. |
| 5 | Causal truth and evidence-only action contracts reviewed separately; a known incorrect balanced posting is caught by pre-commit evidence logic or by the grader, with the detection gap measured | **met; gap measurement pending** | ADR-017 (evidence semantics, detection gap) + Addendum A; OM-08 verifier tests per synchronous cell; KG-06 per-DG oracle tests. The measured gap per DG comes from the campaign. |
| 6 | Counterfactual replay: same-actions and independent live-agent modes, snapshot isolation, state comparison | **met** | KG-20: paired live 30/30 units on 3 scenarios, 15/15 pairs; decision-log action replay ×3 COMPLETED with `snapshot_verified: true` (`docs/plans/evidence/KG-20-teval03.md`, `docs/plans/evidence/live-stack-2026-12-16.md`). |
| 7 | A reviewer can trace any showcased action: proposal → OPA decision → verified evidence → DB state → monitor → receipt → grade | **met (SCRIPTED cases)** | Console `/runs/<run>` trace (OM-21/22); `make demo-run` + `make demo-live STEP=verify`; demo script steps 3–6 (`docs/demo-script.md`). |
| 8 | Release reproduces a smoke result and a 5–7 minute local demo without HPC | **met for the smoke result; the recording is pending** | README "Smoke subset"; SH-16 rehearsals 1 + 2 green on 2026-12-16 (`docs/demo-script.md` rehearsal log). Recording: pending (Om). |
| 9 | Citations / standards, the original PoC discrepancy, experiment amendments and known limitations are documented | **met** | `docs/sources-verification.md`; report §8 (POC-REPORTED); `docs/experiment-amendments.md` (AMENDMENT-1, AMENDMENT-2); report §10. |
| 10 | README and demo explain real findings, limits and each teammate's contributions; no untested production / regulatory claims | **pending results** | README (#264); report §10. Contributions: Om = authority and platform (below the tool boundary), CI/CD; Kunal = intelligence and evidence (above it); see `docs/team/OM.md`, `KUNAL.md`. Findings section waits for `make analyze`. |

## Unmet or partial (also in report §10)
- H1–H3 underpowered at N = 40 (AMENDMENT-2); the blind set (SH-11) not run; the frontier and Explorer arms cut.
- In the pilot, the 3B model reached no correct outcome (item 2). Under `full`, every correction and classification
  was denied and only escalations executed.
- SH-20: the generator misses the ≥ 95% held-out OCR-gate target (pix2pix 35/40), and FID/KID are not computed.
- OM-35: a supervisor stopped mid-run → `not_evaluated` is unit-tested only, not shown live.
- KG-14 open red-team items; KG-13 supervisor export VERIFY; KG-07 live MCP parity not run.
