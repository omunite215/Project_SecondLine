# MCP adapter (`services/mcp-adapter`)

The MCP adapter is the tool surface the LLM agent talks to. It exposes exactly the §10 tool catalog over MCP (stateless Streamable HTTP at `/mcp`, health at `/healthz`) and forwards every call to the gateway. It is deliberately **thin and unprivileged**: no database, OPA, Redis or secrets. In compose it sits on the `edge` network only, together with the gateway. The adapter makes no decisions. Arguments are forwarded unchanged, so every attempt lands in the gateway's decision log. The ledger then validates and commits, and the grader scores the result (ADR-013).

**Owner:** Om. Kunal reviews the tool descriptions. Python 3.12 · official MCP SDK `mcp==2.3.0` (pinned in ADR-013).

## Status

Built (OM-06), with tests in this folder:

- `tools/list` and `tools/call` only,
- a generated catalog with a drift test,
- a truth scan of the descriptions,
- gateway contract tests against a fake gateway (SIMULATED).

A separate network-boundary test checks the compose networks against a running stack.

## Layout

| path | what it does |
|---|---|
| `src/sl_mcp/server.py` | low-level MCP server: `tools/list` + `tools/call`, no instructions; env `GATEWAY_URL`, `MCP_ALLOWED_HOSTS` |
| `src/sl_mcp/tools.py` | MCP tool list from the catalog; annotations from contract risk (read / restricted / high) |
| `src/sl_mcp/forward.py` | httpx → gateway `POST /v1/runs/{run_id}/tools/{tool}`; Authorization + `traceparent` passed through |
| `src/sl_mcp/catalog.py`, `catalog.json` | builds the catalog from `packages/contracts/tools` + descriptions; `catalog.json` is **generated** |
| `descriptions/<tool>.md` | LLM-facing text: factual, no steering, no policy hints, no truth |
| `tests/` | catalog drift + truth scan, real MCP client `tools/list`, gateway contract tests |

## Run and test

```bash
make test-mcp                                              # catalog, tools/list, gateway contract tests
uv run --package sl-mcp python -m sl_mcp.server            # local server (needs GATEWAY_URL)
uv run --package sl-mcp python services/mcp-adapter/scripts/gen_catalog.py   # regenerate catalog.json
make up PROFILES="core app"                                # then the network-boundary test:
python3 -m unittest discover -s tests/infra -p 'test_om_06*'
```

Regenerate `catalog.json` after any contracts version bump, or the drift test fails.

## Key interfaces

- Consumes `packages/contracts/tools/*.input.schema.json` / `*.output.schema.json` (and `tools/INDEX.json`). Forwards to the gateway API in `packages/contracts/openapi/gateway-tools.yaml`.
- The adapter answers on its own in only two cases, both with fixed text: `PERMISSION_DENIED` for an unknown tool and `RETRYABLE_UNAVAILABLE` for an unreachable or malformed gateway.
- Nothing from the §10 NOT-exposed list is ever offered.
- **Truth isolation / injection:** evidence text comes back only in `read_evidence`'s `content` field, marked `untrusted: true`. It is never echoed into descriptions or error messages. Descriptions carry no hidden truth.
- Changing a description changes agent behavior, so Kunal approves that PR.

## Links

- Agent notes: [CLAUDE.md](CLAUDE.md)
- [ADR-013 service boundaries + MCP adapter](../../docs/adr/ADR-013-service-boundaries-mcp-adapter.md)
- Spec §10 (tool catalog): `docs/spec/sections/10-tool-catalog-and-llm-workflow.md`
