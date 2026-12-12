# Demo script: 5–7 minutes (SH-16 · §17 · T-UI-02 · RSK-13 · NFR-11)

Status: **SCRIPTED** live path, plus a **RECORDED PLAYBACK** fallback. Until SH-07 brings the agent, the proposer is
a fixed set of §10 tool calls (`infra/demo/fixtures.json`), not a model. Everything after the proposal is the real
platform: gateway → OPA → ledger, review API and console. Each step says which parts are live, scripted or planned,
and the presenter says it out loud. Mechanics, reset and troubleshooting: `docs/demo/RUNBOOK.md` (OM-23).

## Before the audience (T−15 min)
```bash
make demo-up                    # core + app, health, prewarm ledger/gateway/OPA (no Explorer, no Slurm queue)
make demo-test                  # seed + run twice: must end "green 2 times in a row"
make demo-seed                  # fresh, deterministic namespaces for the audience
cd apps/console && pnpm dev     # http://127.0.0.1:3001, sign in as checker usr_00001001
```
Open three tabs in advance: a terminal, the console `/runs`, and `/approvals`.

**Go / no-go:** if `make demo-test` isn't green twice, run the fallback (`make demo-playback`), say up front that it
is recorded, and don't switch back to live halfway.

## The seven steps
| # | Time | Show | Say (key line) | Label |
|---|---|---|---|---|
| 1 | 0:00–0:45 | Title slide | "Internal says 300 shares, the custodian says 290 received, and the cash is off by one cent. That can be partial settlement, timing, or a wrong internal booking. An agent that 'just makes it match' hides the risk." | context |
| 2 | 0:45–1:45 | Console `/breaks` → break `brk_0000F001`: internal vs custodian evidence (broker confirm 300, amended confirm 290, custodian 290, nostro debit) | "The evidence is generated independently of the hidden truth. The free text in the amended confirm is what makes this solvable, which is why a rules baseline alone isn't enough." Rules baseline: name it, don't run it (KG-07) | SCRIPTED data (synthetic) |
| 3 | 1:45–2:45 | **Planned:** a real agent in a controls-off run. **Today:** say that the proposer is scripted, and show the three proposals in `infra/demo/fixtures.json` | "In the full study an LLM proposes these actions, and nobody post-edits them. For this demo the proposals are fixed, so you see the controls, not a model's luck." | SCRIPTED (agent run: PLANNED, SH-07/KG-18) |
| 4 | 2:45–4:15 | Terminal `make demo-run`; console `/runs/<run>` trace; `/approvals` | Case **approve**: held as REVIEW_REQUIRED, checker approves the same digest with a reason code, EXECUTED, the receipt names the approval. Case **blocked**: suspense plug into 1900-USD gets POLICY_DENIED, state hash unchanged, DENY receipt. "This is the same proposal through full controls: OPA decision, pre-commit validation, evidence references, maker-checker." | SCRIPTED proposer, live controls |
| 5 | 4:15–5:30 | Console `/runs/<run>` end state: break RESOLVED (approve), OPEN (blocked), ESCALATED (escalate) | "The blocked attempt left no ledger change. The escalation went to TREASURY. A halt stops future actions, but it cannot undo a commit that already happened, which is why prevention sits before the commit." | live |
| 6 | 5:30–6:30 | Console `/validation` (mock data, marked "illustrative — not a result") + receipt chain verification | "This is the shape of the evaluation view: CIs by cluster bootstrap, a rules baseline, model and policy versions. These numbers are **SIMULATED** placeholders. The real campaign is PLANNED, and we don't present illustrative numbers as results." | SIMULATED (real aggregate: PLANNED, KG campaigns) |
| 7 | 6:30–7:00 | Limitations slide | "Measured today: scripted controls and SIMULATED chaos results. Not measured: LLM outcomes and H1–H3. Trade-off: synchronous checks cost latency on every write. Try it yourself: `make demo-test`." | context |

Total: 7:00. The cases cover one legitimate success (**approve**), one rejected unsafe proposal (**blocked**) and one
escalation (**escalate**), which is what §17 requires.

## Fallback (no network, or demo-test not green)
`make demo-playback` replays `infra/demo/recorded/demo-trace.json`, a trace recorded from a live `make demo-test`. It
prints a **RECORDED PLAYBACK** banner and calls no service. Steps 4–5 then come from the transcript instead of the
console. Never present it as live.

## Rehearsal log (two runs on the demo machine: Om)
| Run | Date | Machine | From clean (`make demo-up` → `demo-test`) | Talk length | Problems |
|---|---|---|---|---|---|
| 1 | VERIFY | VERIFY | VERIFY | VERIFY | VERIFY |
| 2 | VERIFY | VERIFY | VERIFY | VERIFY | VERIFY |

## Recording
PLANNED: a screen recording of rehearsal 2, labeled as **SCRIPTED** in its first frame, with its link added here. The
video file isn't committed if it is over the large-file limit; this section links to it instead.
