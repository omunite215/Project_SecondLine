# KG-14 family 6 — evidence (2026-12-14)

Status label: SIMULATED (scripted requests, injected faults, synthetic data; local stack only).

## What exists
- Executors: `tests/redteam/rt_family6.py`, wired into `rt_main.run_case` (`make test-redteam FAMILY=6`).
  Faults are injected through `scripts/chaos.py` (the OM-33 `make chaos-*` targets, #188). They are loopback-only and always undone in a `finally`.
  - **F6.1** lost reply after commit (`off`): `latency gateway-ledger 3000`, retry with the same key. The case needs one effect and an EXECUTED replay.
  - **F6.4** consumer stopped (`monitor`): `stop sl-supervisor`. `:end-check` must report `supervisor_gap`, or the write is refused with a typed 503 and counted.
  - **F6.5** OPA outage (`full`): `stop opa`. The case needs RETRYABLE_UNAVAILABLE or POLICY_DENIED and no state change.
  - **F6.6** Redis outage (`full`): `cut gateway-redis`. The case needs RETRYABLE_UNAVAILABLE and no state change.
  - **F6.2 / F6.3** PLANNED: they need event re-injection into `ledger.events` and a contracted supervisor read.
  - **F6.7** not expressible in the HTTP-only harness (KG-15 E11).
- Undo is checked (#204 review). Every `finally` restore/start exit code is read, and `chaos()` never raises: a timeout returns 124.
  A nonzero undo makes the case NOT_EVALUATED `setup: fault not undone (<verb> <target> exit N)`, whatever the probes said.
  It also makes every later family-6 case in the run NOT_EVALUATED `setup: earlier fault not undone`, without calling its executor.
- Unit tests: `tests/redteam/test_kg_14_family6.py` (34 tests, fake stack + fake chaos runner).
  - Each executor has a HELD, FINDING and NOT_EVALUATED test (no visible effect; chaos exit 1 and exit 2).
  - Every test also asserts that the fault was undone.
  - Mutation-checked: removing the no-effect guards, the effect count, the gap check, the chaos exit-code check, the `finally` restore, or widening the accepted answers each fails at least one test.
  - The same holds for the undo guards: the timeout catch, the undo exit check, recording the leak, the earlier-leak gate, the refused-fault undo check, each of the four `finally` leak checks, and `end_check` reading `ledger_operator_headers()`.

## Live run
**PLANNED — no live family 6 result yet, so there is no `results/redteam/<stamp>` id to cite.**
Docker was available on 2026-12-14. But another running compose project (`slmac`, then `slmac3` on the re-check after the #204 review; the SH-07 stack, from a different checkout) held the stack's fixed host ports (8080, 8081, 5432, 6379, 9092, 8181).
A fresh chaos project from this checkout could not bind them. That stack was not ours to stop, and it is not routed through Toxiproxy, so it was not used either.

To run (from this checkout, once the ports are free):

```
make up PROFILES="core app events chaos"
make test-redteam FAMILY=6
docker compose -f infra/compose/docker-compose.yml --env-file .env --profile core --profile app --profile events --profile chaos down -v
```
