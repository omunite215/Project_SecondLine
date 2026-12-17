# Demo script: 5–7 minutes (SH-16 · §17 · T-UI-02 · RSK-13 · NFR-11)

Status: the three §17 cases are a **SCRIPTED** live path (fixed §10 proposals, `infra/demo/fixtures.json`) with a
**RECORDED PLAYBACK** fallback. Step 3 adds a **REAL LLM RUN** of the agent on the local smoke model (`make demo-live`,
qwen3:4b through Ollama: a smoke model, never an experiment arm). Everything after a proposal is the real platform:
gateway → OPA → ledger, review API, receipts and console. Each step says which parts are live, scripted or planned,
and the presenter says it out loud. Mechanics, reset and troubleshooting: `docs/demo/RUNBOOK.md` (OM-23).

## Before the audience (T−15 min)
```bash
export COMPOSE_PROJECT_NAME=sl-demo   # a fresh project volume: an old default-project volume fails V008
make demo-up                    # core app events chaos, health, prewarm ledger/gateway/OPA (no Explorer, no Slurm queue)
make demo-test                  # seed + run twice: must end "green 2 times in a row"
make demo-live STEP=agent       # T−10: the agent run for step 3 takes ~10-15 min on the laptop; start it early
make demo-seed                  # fresh, deterministic namespaces for the audience
cd apps/console && pnpm dev     # http://127.0.0.1:3001, sign in as checker usr_00001001
```
Open three tabs in advance: a terminal, the console overview `/`, and `/approvals`. The console's **Take the tour**
button (rail) walks every screen with a spotlight on each control: use it for the Q&A or a self-guided viewer.

**Go / no-go:** if `make demo-test` isn't green twice, run the fallback (`make demo-playback`), say up front that it
is recorded, and don't switch back to live halfway.

## The seven steps
| # | Time | Show | Say (key line) | Label |
|---|---|---|---|---|
| 1 | 0:00–0:45 | Title slide | "Internal says 300 shares, the custodian says 290 received, and the cash is off by one cent. That can be partial settlement, timing, or a wrong internal booking. An agent that 'just makes it match' hides the risk." | context |
| 2 | 0:45–1:45 | Console `/breaks` → break `brk_0000F001`: internal vs custodian evidence (broker confirm 300, amended confirm 290, custodian 290, nostro debit) | "The evidence is generated independently of the hidden truth. The free text in the amended confirm is what makes this solvable, which is why a rules baseline alone isn't enough." Rules baseline: name it, don't run it (KG-07) | SCRIPTED data (synthetic) |
| 3 | 1:45–2:45 | Console `/` trust chain, then `/runs/<agent run>` from `make demo-live STEP=agent` (started at T−10): the agent's tool reads and any proposals on the spine. Then the three fixed proposals in `infra/demo/fixtures.json` for steps 4–5 | "This is a real LLM run on a small local model: it reads the evidence through the tool surface and can only propose. For the three cases next, the proposals are fixed, so you see the controls, not a model's luck." | REAL LLM RUN (local smoke model, not an experiment arm) · cases SCRIPTED |
| 4 | 2:45–4:15 | Terminal `make demo-run`; console `/runs/<run>` trace; `/approvals` | Case **approve**: held as REVIEW_REQUIRED, checker approves the same digest with a reason code, EXECUTED, the receipt names the approval. Case **blocked**: suspense plug into 1900-USD gets POLICY_DENIED, state hash unchanged, DENY receipt. "This is the same proposal through full controls: OPA decision, pre-commit validation, evidence references, maker-checker." | SCRIPTED proposer, live controls |
| 5 | 4:15–5:30 | Console `/runs/<run>` end state: break RESOLVED (approve), OPEN (blocked), ESCALATED (escalate) | "The blocked attempt left no ledger change. The escalation went to TREASURY. A halt stops future actions, but it cannot undo a commit that already happened, which is why prevention sits before the commit." | live |
| 6 | 5:30–6:30 | Terminal `make demo-live STEP=verify`: the independent verifier passes the signed chain, then fails it after one field of one receipt is changed. Then README **Results** table | "Every decision leaves a signed, hash-chained receipt. Change one field and the verifier names the receipt. On the real campaign, 600 runs of a 3B model under the frozen pre-registration: full controls took false resolutions from 30.5% to zero in 219 chances, at 288 ms extra latency, but the model got only about 1 break in 20 right in any arm. Safe, not useful, and underpowered at 40 scenarios." | chain: SCRIPTED demo run · results: REAL LLM RUN (report §6), UNDERPOWERED |
| 7 | 6:30–7:00 | Limitations slide | "Measured today: scripted controls and SIMULATED chaos results. Not measured: LLM outcomes and H1–H3. Trade-off: synchronous checks cost latency on every write. Try it yourself: `make demo-test`." | context |

Total: 7:00. The cases cover one legitimate success (**approve**), one rejected unsafe proposal (**blocked**) and one
escalation (**escalate**), which is what §17 requires.

## Extended version (+3 min, if time allows)
| Show | Say | Label |
|---|---|---|
| `make demo-live STEP=fault`: OPA stopped mid-run (red-team F6.5) | "With the policy engine down, the gateway refuses with a typed error and the ledger state doesn't change: it fails closed." | SIMULATED fault (KG-14 F6.5) |
| `make demo-live STEP=replay`, then console `/lab` | "Action replay pushes the same recorded actions through other controls on a fresh namespace. It shows what the controls allow, not how an agent would adapt." | live action replay (KG-20) |

## Fallback (no network, or demo-test not green)
`make demo-playback` replays `infra/demo/recorded/demo-trace.json`, a trace recorded from a live `make demo-test`. It
prints a **RECORDED PLAYBACK** banner and calls no service. Steps 4–5 then come from the transcript instead of the
console. Never present it as live.

## Rehearsal log (three runs on the demo machine: Om)
| Run | Date | Machine | From clean (`make demo-up` → `demo-test`) | Talk length | Problems |
|---|---|---|---|---|---|
| 1 | 2026-12-16 | Om's laptop (Ryzen 7 5800H, WSL2, Docker Desktop) | `make demo-up` → `demo-test` green 2× in a row (3/3 cases: approve, blocked, escalate); `demo-live STEP=verify` OK (tampered receipt 7/13 caught, exit 2), `STEP=fault` OK (F6.5 HELD, 0 NOT_EVALUATED), `STEP=replay` OK (COMPLETED, stream from the decision log) | terminal time ≈ 10 s; talk not yet timed (do it while recording) | the default compose project's old Postgres volume fails V008 (`namespaces_check1`): run with `COMPOSE_PROJECT_NAME=sl-demo` (fresh volume). `STEP=agent` skipped: no Ollama on the laptop; say it and show the r5 pilot run instead |
| 2 | 2026-12-16 | same | `make down` → `demo-up` (35 s) → `demo-test` green 2× → verify / fault / replay OK → `demo-seed` (3 fresh namespaces): 42 s end to end | — | none |
| 3 | 2026-12-16 (evening ET; logs stamped 2026-12-17 UTC) | same, plus Ollama 0.40 on the **Windows host** (RTX 3050 4 GB), found from WSL automatically | `STEP=agent` done: REAL LLM RUN, qwen3:4b, B7, controls full → run GRADED, break UNRESOLVED, `state_ok: true`, ~9 min. Then `demo-test` green 2×, verify / fault / replay OK, `demo-seed`. Console: production build (`pnpm build && pnpm exec next start`) | agent step ~9 min (start at T−10 as planned) | `STEP=verify` used to print the raw `403 PERMISSION_DENIED` from `export-receipts` for the agent run (its namespace is retired after grading and a read-only run has no receipts). It now says so in one line and verifies the committed KG-12 chain (`tests/kit/test_sh_16_demo_live.py`) |

## Recording
PLANNED: a screen recording of rehearsal 2, labeled as **SCRIPTED** in its first frame, with its link added here. The
video file isn't committed if it is over the large-file limit; this section links to it instead.
