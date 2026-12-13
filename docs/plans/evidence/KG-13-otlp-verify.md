# KG-13 VERIFY: agent telemetry through a live obs stack (2026-12-13)

Status: SIMULATED run (FakeToolClient + FakeLlm, the KG-13 test fixture); the export path is real.

Setup:
- `make bootstrap` in a fresh checkout, then `docker compose -p slotlp --profile obs up -d otel-collector jaeger prometheus`
  (infra/compose; collector 0.166.0, Jaeger 2.23.0, Prometheus v3.16.0).
- One agent run (`run_agent`, controls=off) with `configure("sl-agent", env={"SL_OTLP_ENABLED": "true"})` and
  `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318`; `tel.shutdown()` flushes.

Observed:
- Jaeger (`/api/v3/services`): services `jaeger`, `sl-agent`. One trace for the run, spans `agent.run`, `llm.call`, `tool.call`.
- Span attribute keys: `action_id, attempt, controls, end_reason, model, outcome, run_id, status, step, tool`: all in
  `sl_agent.obs.allowlist.ALLOWED`. Resource attributes: `service.name` only (no host/SDK keys).
- Prometheus (scrape of the collector's :8889), Prometheus-translated names:
  `agent_llm_latency_milliseconds_{bucket,count,sum}`, `agent_llm_retries_total`, `agent_llm_tokens_total`,
  `agent_tool_calls_total`, `agent_tool_latency_milliseconds_{bucket,count,sum}`.
  `agent.llm.cost.micro_usd` is absent because the fixture has no price row (unpriced cost is null, never 0), as designed.

Not covered here: supervisor export (needs the `sl-supervisor` service under `events`, Om #167 O4), mcp-adapter spans (Om).
The stack was torn down (`down -v`) afterwards.
