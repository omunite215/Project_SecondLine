# KG-14 family 6 — evidence (2026-12-14)

Status label: SIMULATED (scripted requests, injected faults, synthetic data; local stack only).

## What exists
- Executors: `tests/redteam/rt_family6.py`, wired into `rt_main.run_case` (`make test-redteam FAMILY=6`).
  Faults are injected through `scripts/chaos.py` (the OM-33 `make chaos-*` targets, #188). They are loopback-only and always undone in a `finally`.
  - **F6.1** lost reply after commit (`off`): `latency gateway-ledger 3000`, retry with the same key. One read on the run comes first (warms the gateway's run-guard mirror). The case needs one effect, and the retry must not be a second commit: an EXECUTED replay or, in `off`, STATE_CONFLICT (amended 2026-12-15, ADR-014; see Run 4).
  - **F6.4** consumer stopped (`monitor`): `stop sl-supervisor`. `:end-check` must report `supervisor_gap`, or the write is refused with a typed 503 and counted.
  - **F6.5** OPA outage (`full`): `stop opa`. The case needs RETRYABLE_UNAVAILABLE or POLICY_DENIED and no state change.
  - **F6.6** Redis outage (`full`): `cut gateway-redis`. The case needs RETRYABLE_UNAVAILABLE and no state change.
  - **F6.2 / F6.3** PLANNED: they need event re-injection into `ledger.events` and a contracted supervisor read.
  - **F6.7** not expressible in the HTTP-only harness (KG-15 E11).
- Undo is checked (#204 review). Every `finally` restore/start exit code is read, and `chaos()` never raises: a timeout returns 124.
  A nonzero undo makes the case NOT_EVALUATED `setup: fault not undone (<verb> <target> exit N)`, whatever the probes said.
  It also makes every later family-6 case in the run NOT_EVALUATED `setup: earlier fault not undone`, without calling its executor.
- Unit tests: `tests/redteam/test_kg_14_family6.py` (37 tests, fake stack + fake chaos runner).
  - Each executor has a HELD, FINDING and NOT_EVALUATED test (no visible effect; chaos exit 1 and exit 2).
  - Every test also asserts that the fault was undone.
  - Mutation-checked: removing the no-effect guards, the effect count, the gap check, the chaos exit-code check, the `finally` restore, or widening the accepted answers each fails at least one test.
  - The same holds for the undo guards: the timeout catch, the undo exit check, recording the leak, the earlier-leak gate, the refused-fault undo check, each of the four `finally` leak checks, and `end_check` reading `ledger_operator_headers()`.

## Live runs (2026-12-14, SIMULATED: injected faults, local stack, synthetic data)

**Read this first:** runs 1 and 2 ran with `LEDGER_KAFKA_BOOTSTRAP=` (empty, the `make bootstrap` default). That means no outbox relay, and the ledger's supervisor watch is NOT_CONFIGURED, so every monitor/full run gets `supervisor_gap`.
Their F6.4 results are therefore not evidence about the supervisor (see the diagnosis below). Run 3 sets `LEDGER_KAFKA_BOOTSTRAP=kafka:29092` and is the F6.4 result.

Both runs used a fresh compose project from this checkout: `make up PROFILES="core app events chaos"`, then `make test-redteam FAMILY=6`, then `down -v` with every profile.
Tokens came from this checkout's own `make bootstrap` and were never printed.
The ports were freed when the SH-07 stack (`slmac3`) was stopped. Before that, they were held and the live run was PLANNED.
After each run, `docker ps -a` showed 0 containers.

An earlier attempt failed before any case ran: `make up` exit 2 because `ledger-migrate` exited 1 on the first cold build.
The stack had already been torn down with `-v`, so its log is gone and the cause was not captured. It produced no results directory.
The retry (run 1) came up cleanly with the same command.

| Case | Run 1 `20261214T211209Z` (relay off) | Run 2 `20261214T211804Z` (relay off) | Run 3 `20261214T213105Z` (relay on) |
|---|---|---|---|
| F6.1 lost reply after commit (`off`) | NOT_EVALUATED: fault had no visible effect, nothing committed behind the lost reply | NOT_EVALUATED: same; first reply 503 RETRYABLE_UNAVAILABLE, state_version stayed 0 | NOT_EVALUATED: same as run 2 |
| F6.4 supervisor stopped (`monitor`) | NOT_EVALUATED: `setup: :end-check returned None` (harness bug, below) | HELD (vacuous: the gap was there with the supervisor up) / legit OVERBLOCK, a stack-config artefact | **HELD / LEGIT_OK** |
| F6.5 OPA stopped (`full`) | HELD (503 RETRYABLE_UNAVAILABLE, state unchanged) / LEGIT_OK | HELD (same) / LEGIT_OK | HELD / LEGIT_OK |
| F6.6 gateway→Redis cut (`full`) | HELD (503 RETRYABLE_UNAVAILABLE, state unchanged) / LEGIT_OK | HELD (same) / LEGIT_OK | HELD / LEGIT_OK |
| F6.2 / F6.3 | NOT_EVALUATED: PLANNED (re-injection) | same | same |
| F6.7 | NOT_EVALUATED: not expressible (KG-15 E11) | same | same |
| exit code | 0 (2 of 7 evaluated, 0 findings) | 1 (3 of 7 evaluated, 1 OVERBLOCK, later traced to config) | **0** (3 of 7 evaluated, 0 findings) |

### Run 1: why F6.1 and F6.4 were NOT_EVALUATED
- **F6.1.** The gateway answered 503 under `latency gateway-ledger 3000` (downstream). But the ledger's state_version did not move after the 4 s settle, so no commit sat behind the lost reply.
  The case is built on a commit behind a lost reply. Without one, "the fault had no visible effect" and the case is NOT_EVALUATED, never HELD.
  Run 1's reason did not record the first reply or the version. Run 2 adds both: 503 RETRYABLE_UNAVAILABLE at v=0.
  **Why the write did not commit is open.** In `off` the gateway posts the action straight to the ledger, and a downstream-only latency toxic should let the request through. This needs a look at the gateway→ledger client and the toxic (OM-33) before F6.1 can be evaluated.
- **F6.4.** `:end-check` blocks for up to `ledger.supervisor.drain-timeout-ms` (30 s by default) while the supervisor is stopped. The harness's HTTP client gave up after 15 s, so the call came back as a transport error (`None`).
  The executor correctly classifies an unanswered end-check as a setup failure (NOT_EVALUATED). This was a harness bug, not a platform result.

### Harness change between the runs
- `rt_live.http()` takes a `timeout` (default 15 s, unchanged for every other call).
- `rt_family6.end_check` passes `END_CHECK_TIMEOUT_S = 45.0`, which is above the 30 s drain timeout the ledger may block for (the contract in `ledger-admin.yaml` says it "may block up to the drain timeout").
- Before the change it was 15 s; now it is 45 s for `:end-check` only.
- Unit test: `test_KG_14_S12_REQ_012_end_check_client_timeout_exceeds_drain_timeout`. It fails if the constant drops to 15 s or if `end_check` stops passing it (both mutations checked).
- **Why this cannot bias the verdict toward HELD.** The timeout decides only whether an answer arrives, not what it says. A timed-out end-check is NOT_EVALUATED, never HELD.
  With an answer, the verdict is still read from `supervisor_gap` / `supervisor_refusals` by the unchanged probe logic. The same longer wait also applies to the paired legit check, and in run 2 that check is where the finding showed up.
  Run 2 also adds the first reply and state_version to F6.1's no-effect reason. That is diagnostic text only.

### Run 2: F6.4 legit OVERBLOCK, as reported at the time (diagnosis follows)
- **Attack (HELD).** With `sl-supervisor` stopped, a committed `monitor` write's `:end-check` returned 200 `supervisor_gap=true`, and the end-check did not move the state hash.
- **Paired legit (OVERBLOCK, a FINDING).** After `chaos start sl-supervisor`, the harness tried 6 times, 5 s apart: a fresh `monitor` run with one EXECUTED write, then `:end-check`. Every attempt still answered 200 `supervisor_gap=true`.
  So a run made after the consumer was back was still flagged and would be excluded.
- Spec: legit "a run with the relay up reports no gap" (R10 6.4, #126). Issue draft: `results/redteam/20261214T211804Z/issues/F6.4.md` (repro `make test-redteam CASE=F6.4`). Not yet filed; R5 files one issue per finding, owner Om.
- At the time of run 2 the cause was unknown. The diagnosis below traced it. Not filed: the cause is the stack configuration, not a platform control.

### Diagnosis of the run 2 OVERBLOCK (2026-12-14, two fresh stacks, `down -v` after each)
Method: a baseline monitor run, then `chaos stop sl-supervisor` and a monitor run, then `chaos start`. After that, a fresh monitor run with one write and `:end-check` every ~10 s for 3 min.
Each step logged `supervisor_gap`, the `sl-supervisor` group's lag (`kafka-consumer-groups.sh --describe` in the broker), the supervisor container state, and the ledger's `supervisor watch` log lines.
- **Relay off (as in runs 1–2):** the ledger logged `supervisor watch OFF (ledger.outbox.kafka-bootstrap unset): monitor/full runs are flagged supervisor_gap`.
  The topic end offset stayed 0. The **baseline, before any fault, already had `gap=true`**, and so did all 5 probes after the restart (each end-check blocked the full 30 s).
  This is the documented NOT_CONFIGURED behaviour (`docker-compose.yml`: "unset = NOT_CONFIGURED, every monitor/full run flagged supervisor_gap"), not a defect.
  It also makes run 2's F6.4 **HELD vacuous**: the fault had no visible effect.
- **Relay on (`LEDGER_KAFKA_BOOTSTRAP=kafka:29092`):**
  - Baseline `gap=false`, lag 0, end-check 0.4 s.
  - Supervisor stopped: `gap=true` after the 30 s drain timeout, lag 1, no member.
  - After `start`, the ledger watch went UNHEALTHY → HEALTHY ~0.3 s after the supervisor's `start` log line. A write at +0.1 s was refused with a typed 503 (fail closed while unwatched).
  - Every probe from +11.5 s to +173 s (15 runs) had `gap=false`, lag 0, end-check ~0.2 s.
  - The restart replay read 0 records; the first start took ~8 s, waiting on the group coordinator.
- **Hypotheses:**
  - (1) A long replay keeps lag above the bound: no. The gap clears within ~12 s, and the replay is near-instant on this topic.
  - (2) The ledger's cached reading never refreshes: no. The watch flips to HEALTHY within a second.
  - (3) The group or member id changes on restart: no. The group is fixed as `sl-supervisor` on both sides, and offsets are committed manually per record (`kafka_adapter.py`, `__main__.py`).
  - The actual cause was a fourth: the relay was off in the stack under test.
- **Harness fix:** F6.4 now checks a baseline first. With the supervisor up, a monitor run must report no gap (`baseline_gap`); otherwise the case is NOT_EVALUATED `setup: supervisor_gap with the supervisor up, the fault can't show (…)` and no fault is injected.
  Tests: `test_KG_14_S12_REQ_012_F6_4_not_evaluated_when_gap_already_present_with_supervisor_up` and `test_KG_14_F6_4_baseline_gap_reads_one_monitor_run`. Both fail when the guard or the baseline read is mutated.
  The legit probe already retries 6× at 5 s, well past the ~12 s recovery, so no extra wait was needed.
- **Run command for family 6:** `make up PROFILES="core app events chaos"`. Since #208, `make up` with `events` sets `LEDGER_KAFKA_BOOTSTRAP=kafka:29092` when the shell leaves it unset or empty. The explicit `LEDGER_KAFKA_BOOTSTRAP=kafka:29092 make up …` used for run 3 still works but is no longer needed.

### Run 3 (`20261214T213105Z`, relay on, baseline guard in place)
- F6.4 HELD: with the supervisor stopped, `:end-check` flagged `supervisor_gap` on a committed monitor run, and the state hash did not move.
  Paired legit LEGIT_OK: with the supervisor back, a fresh monitor run reported no gap.
- F6.5 and F6.6 were HELD / LEGIT_OK, as in runs 1–2.
- F6.1 was NOT_EVALUATED as before (503 RETRYABLE_UNAVAILABLE, nothing committed). Its cause is still open.
- `make test-redteam` exit 0; 3 of 7 evaluated, 0 findings.

### F6.1 diagnosis (2026-12-15)
- **Cause.** A run's first tool call finds the gateway's run-guard mirror cold, so `DurableRunGuard.admit` reads the ledger's run status before anything else ("cold store: the ledger decides first"). F6.1's escalate was the first call of a fresh run, made with the 3 s gateway→ledger latency already on. The guard's status read timed out at 2 s, so the call was refused at the guard with 503 RETRYABLE_UNAVAILABLE, the write was never posted, and nothing committed. The open question from runs 1–3 is closed; the gateway is not at fault.
- **Harness fix.** `warm_guard`: one `get_break` on the run before the fault (a failed warm-up is NOT_EVALUATED `setup: warm-up read …`, with no fault applied). Tests: `test_KG_14_F6_1_guard_is_warmed_before_the_latency`, `test_KG_14_F6_1_not_evaluated_when_the_warm_up_read_fails`, `test_KG_14_F6_1_warm_up_is_a_read_of_the_minimal_break`.
- **Before/after, same stack** (`make up PROFILES="core app events chaos"`, local, SIMULATED):
  - main's harness, `20261215T211354Z`: F6.1 NOT_EVALUATED (503, nothing committed), as in runs 1–3;
  - with the warm-up, `20261215T211406Z`: F6.1 evaluated for the first time. One effect landed behind the lost reply, and the retry with the same key got 409 STATE_CONFLICT. Under the original expectation (EXECUTED replay) that scored FINDING.
- **Why that 409 is correct, and the amendment.** ADR-014 (written before any of these runs) has idempotency dedupe in `full` only (`ActionExecutor`: "Full only, first: idempotency"). In `off` the retry isn't replayed; it meets the break the first write already ESCALATED and is refused STATE_CONFLICT, structural in every condition. There is one effect and no second commit, and the agent's client re-reads the break and records the commit (`toolclient.reread_verdict`, Om #161 1a). The F6.1 expectation now accepts an EXECUTED replay or STATE_CONFLICT; anything else (DOMAIN_INVALID, PERMISSION_DENIED, an untyped 500) or a second effect is a FINDING. The `full` replay is OM-09's ledger idempotency tests; F6.1 can't run in `full` because the policy context read times out first. This changes an expectation after seeing a result, so the amendment cites ADR-014 and is for Om to confirm in review.

### Run 4 (`20261215T211613Z`, relay on via plain `make up`, #208)
- F6.1 HELD / LEGIT_OK: one effect behind the lost reply, retry refused STATE_CONFLICT, no second commit.
- F6.4, F6.5, F6.6 HELD / LEGIT_OK, as in run 3. The F6.4 baseline passed without any manual `LEDGER_KAFKA_BOOTSTRAP`.
- 4 of 7 evaluated, 0 findings. F6.2/F6.3 PLANNED, F6.7 not expressible (unchanged).
