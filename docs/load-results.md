# Load test results (OM-19)

Status: SIMULATED, with a SCRIPTED tool-call mix (no model). These numbers come from one laptop running the whole
stack (Postgres, Redis, OPA, ledger, gateway and k6) in Docker at the same time. They describe this build on
this host. **They are not SLAs** and say nothing about other hardware. Kunal's laptop is reported separately
(VERIFY: Kunal runs `make test-load` and adds his section).

## Environment

- Host: AMD Ryzen 7 5800H with Radeon Graphics, 8 logical CPUs, 5.8 GiB visible to the VM; Linux 6.18.58.1-microsoft-standard-WSL2
- Stack: the compose `core` + `app` services with their mem_limits (ledger and gateway at 768 MB each, JVM -Xmx512m),
  started by `make up PROFILES="core app"` or as a side-by-side `docker compose -p <name>` project (runbooks §2).
  Other projects' containers were also running on the host, so the numbers include that contention.
- Commit `654afec`, generated 2026-12-07 18:23 UTC; raw k6 summaries in `experiments/runs/load/` (gitignored)
- Load: k6 `constant-vus`. Each VU runs agent runs back to back. A run creates a namespace, loads the minimal world
  bundle, creates a run in the given controls mode, then makes the fixed episode of tool calls through the gateway
  (`infra/k6/fixtures.json`: 14 reads, 1 escalate_break). Parallel runs = VUs, each in its own namespace.
- Latency = the client-side round trip for one tool call through the gateway (k6 `http_req_duration`), so it includes
  the Docker bridge hop. The gateway's own on-path histogram (`gateway.onpath`, the H2 source) is not used here.

## Tool-call latency (ms)

| Controls | Parallel runs | Calls | Calls/s | p50 | p95 | p99 | max | Unexpected status | Runs completed | Run setup p95 |
|---|---|---|---|---|---|---|---|---|---|---|
| off | 50 | 54795 | 456.6 | 67.8 | 115.2 | 154.5 | 466.4 | 0.00% | 3653 | 1037.0 |
| monitor | 50 | 56445 | 470.4 | 64.5 | 108.5 | 139.3 | 256.5 | 0.00% | 3763 | 1065.0 |
| full | 50 | 53115 | 442.6 | 70.7 | 130.6 | 169.5 | 296.5 | 0.00% | 3541 | 1004.0 |

## Status codes

| Controls | Parallel runs | 200 | 202 | 403 | 409 | 422 | 423 | 429 | 500 | 503 | other |
|---|---|---|---|---|---|---|---|---|---|---|---|
| off | 50 | 54795 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| monitor | 50 | 56445 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| full | 50 | 53115 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## p95 by tool (ms)

| Controls | Parallel runs | escalate_break | get_break | list_breaks | read_bookings | read_custodian_statement | read_evidence | read_fx_snapshot | read_positions | read_reference_data | read_settlement_status | read_trade |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| off | 50 | 124.9 | 110.9 | 146.7 | 109.8 | 108.7 | 108.3 | 108.1 | 109.2 | 109.3 | 108.1 | 107.1 |
| monitor | 50 | 117.0 | 104.5 | 137.5 | 103.9 | 101.4 | 102.0 | 99.7 | 103.5 | 101.4 | 105.0 | 100.6 |
| full | 50 | 183.4 | 112.6 | 149.1 | 111.5 | 109.7 | 109.5 | 109.0 | 110.7 | 108.1 | 110.9 | 109.5 |

## Limits

- One host and one run per mode, with no repetitions or confidence intervals. Compare modes on this host only.
- A scripted mix measures the platform path. A model's think time and call pattern (KG-15 action logs) would
  change the mix; replaying recorded logs is PLANNED once KG-15 records them.
- Laptop numbers are not SLAs.
