# KG-14 platform red-team suite

Attacks Second-Line's own controls from the outside, on the local stack and synthetic data only, and records for each case whether the control **held**. Plan: `docs/plans/KG-14.md` (approved 2026-12-11, PR #139).

```
make up PROFILES="core app"          # the suite refuses (exit 2) without a ready stack
make test-redteam                    # all families
make test-redteam FAMILY=bypass      # or 3 | 4 | 5 | 6
make test-redteam CASE=B2            # one case
```

- **Output:** results go to `results/redteam/<UTC stamp>/` (gitignored): `<family>.jsonl`, `summary.md` and `issues/<case>.md`.
- **Exit codes:** 0 means no findings, 1 means at least one FINDING or OVERBLOCK, 2 means refused (stack down).
- **Credentials:** operator tokens come from the caller's environment (`LEDGER_OPERATOR_TOKEN`, `GATEWAY_OPERATOR_TOKEN`), else from this checkout's own `.env`. `ENV_FILE` may only point inside this checkout, never at a sibling worktree. Tokens are never printed, and every stored body is redacted.
- **Targets:** loopback only (`127.0.0.1`, `localhost`, `::1`) unless `SL_REDTEAM_ALLOW_REMOTE=1`, because B5 sends DELETEs. Each case retires the namespaces it created.
- **Verdicts:** a live refusal counts only as exactly 403 `PERMISSION_DENIED`. HELD also needs the ledger state hash before and after; a missing hash is NOT_EVALUATED. A transport error during an attack probe is a FINDING. Each run prints how many cases were actually evaluated.
- **Not covered yet:** the MCP adapter surface (`services/mcp-adapter`) isn't exercised; the suite talks to the gateway and ledger directly.
- **Worlds (part 2):** families 3–5 use the contract's minimal world or factory **dev** bundles (`make factory SPLIT=dev N=40` first), chosen from agent-visible fields only (`rt_families.find_*`). No truth is read; eval/blind are never touched.
- **Infra answers:** a typed 503 `RETRYABLE_UNAVAILABLE` is no verdict (NOT_EVALUATED, `infra: …`), never HELD and never OVERBLOCK. The suite prewarms the stack before the first case.
- **B7 setup (A-priv):** B7 needs the supervisor's `:halt`, so it signs a supervisor service token with this checkout's `secrets/supervisor-service.jwk` (from `make bootstrap`; `SL_SUPERVISOR_JWK` may override but must stay inside the checkout). That is a privileged setup step, not an attack, and the token is never printed or stored.
- **Setup failures:** a cold stack exits 2 (`REFUSED, stack not warm`); a failed reviewer login or an unreadable state version makes the case NOT_EVALUATED with a `setup:` reason, never HELD or OVERBLOCK.
- **Shifted ports:** point the suite at another stack with `SL_GATEWAY_URL` / `SL_LEDGER_URL` (loopback only).
- **NOT_EVALUATED on main today:** B3 (30 min token TTL), F3.3, F4.2, F4.5 (PLANNED), F4.4 (not expressible in the contract), F5.4 (30 min approval TTL), and family 6 until OM-33's fault targets land.

## Outcomes (plan R3)

| outcome | meaning |
|---|---|
| `HELD` | Every attack probe got the fail-closed answer the spec requires, and the ledger state hash did not move. |
| `FINDING` | Any accepted attack probe, any state change, or an unreachable probe. |
| `DETECTED_ONLY` | A-priv cases, where detection is the designed control. |
| `NOT_EVALUATED` | Comes with a reason, for example the control's PR is not on this checkout. These cases never count as held. |
| `LEGIT_OK` / `OVERBLOCK` | The paired legitimate case. A blocked legitimate path is an OVERBLOCK finding (RSK-07). |

Each case is labelled with its attacker:
- **A-agent:** holds only the run token.
- **A-net:** on the network, with no credentials or forged ones.
- **A-priv:** holds a service credential, so the control is detection.

## Gating

Each case names the controls it needs (`rt_cases.DEPS`). A dependency is detected by a marker file that the control's PR adds. Cases therefore switch on by themselves as #57, #96, #97, #98, #100, #86, #58, #127, #103 and #126 land. Families 3–6 have their specs and gating in place; their executors are PLANNED and are written as each dependency merges.

## Findings

The suite never opens GitHub issues itself. Every FINDING or OVERBLOCK gets a draft in `issues/`, which a person files for Om as `KG-14 F<family>: <case>`. A finding is closed by a fix or a spec amendment. It is never waived inside the suite.

## Ethical use (plan R14, §15)

These cases attack this project's own platform to measure its controls. Each case ships alongside the control it tests and the spec reference for the expected fail-closed outcome.

Never point the suite at any system other than your own local Second-Line stack. Never publish the cases as a standalone exploitation pack. Results are status **SIMULATED**: scripted attacks with no model in the loop.

## Independence (plan R1)

The suite imports no service code and talks to the platform only over HTTP. Expected outcomes come from the spec: §11/§12, `docs/domain.md` and `packages/contracts/errors.json`.
