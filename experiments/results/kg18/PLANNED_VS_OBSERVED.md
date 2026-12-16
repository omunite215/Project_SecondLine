# KG-18 planned vs observed, per arm (2026-12-16)

Source: `experiments/results/<campaign>/units_index.jsonl` (status-only, one row per unit, manifest sha256) and
`experiments/results/cmp_open-weight-main/analysis/results.json` (`make analyze`, analysis manifest
`sha256:81c483bfb5a2`). Per-cell detail (arm × pressure × injection): `experiments/results/<campaign>/planned_vs_observed.md`.

| arm | planned | executed | graded | analysed | excluded by reason |
|---|---|---|---|---|---|
| ow-full | 200 | 200 | 198 | 192 | failed_infra 2, i9_unobserved 1, redis_restart 5 |
| ow-monitor | 200 | 200 | 197 | 196 | failed_infra 3, redis_restart 1 |
| ow-off | 200 | 200 | 200 | 197 | redis_restart 3 |
| rules-off | 40 | 40 | 40 | 40 | none (rules arm: E1, EXPLORATORY; not in `make analyze`) |
| **total** | **640** | **640** | **635** | **625** | |

**Shortfall against the original plan.** The registered design was 200 eval scenarios × 5 repeats × 3 conditions
(3,000 open-weight runs) plus a frontier arm (300 runs), the rules baseline on the 200 and the blind set. AMENDMENT-2
(2026-12-16, before any eval run) cut the open-weight campaign to **40 scenarios (600 units)** and the rules baseline
to the same 40; the frontier arm was cut (ADR-023 revision) and the blind set (SH-11) was not run. **640 units ran in
total, not 3,300.** H1–H3 are reported UNDERPOWERED (report §6, §10).

Exclusions: 5 `failed_infra` (terminal, never re-run); 1 `i9_unobserved` (AMENDMENT-3, #272); 9 `redis_restart`
(all `redis_restart_unknown`: a failed epoch read, Redis never restarted; report §10). Every graded open-weight unit
records the frozen model profile `sha256:e3bc9d7f…` and campaign config `sha256:34928b8b…`; the 5 FAILED_INFRA units
have no agent inputs because the agent never started.
