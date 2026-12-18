# services/mcp-adapter — MCP tool surface (owner: Om · descriptions reviewed by Kunal)
Python · official MCP SDK `mcp==2.3.0` (pinned in ADR-013) · stateless Streamable HTTP at `/mcp`, `/healthz`. Thin and unprivileged: no DB, OPA, Redis or secrets; compose puts it on the `edge` network only (with the gateway).
```text
src/sl_mcp/server.py     low-level MCP server: tools/list + tools/call only, no instructions; env GATEWAY_URL, MCP_ALLOWED_HOSTS
src/sl_mcp/tools.py      MCP Tool list from catalog.json; annotations from contract risk (read/restricted/high)
src/sl_mcp/forward.py    httpx → gateway POST /v1/runs/{arguments.run_id}/tools/{tool}; Authorization + traceparent passed through
src/sl_mcp/catalog.py    build() inlines packages/contracts/tools schemas + descriptions; load() reads catalog.json
src/sl_mcp/catalog.json  GENERATED — `uv run --package sl-mcp python services/mcp-adapter/scripts/gen_catalog.py`
descriptions/<tool>.md   LLM-facing text: factual, no steering ("must/always/never"), no policy hints, no truth
tests/                   catalog drift + truth scan, real MCP client tools/list, gateway contract tests (fake gateway)
```
Commands: `make test-mcp` · `uv run --package sl-mcp python -m sl_mcp.server` · network boundary: `make up PROFILES="core app"` then `python3 -m unittest discover -s tests/infra -p 'test_om_06*'`
- Exactly the §10 catalog; nothing from the NOT-exposed list. Regenerate catalog.json after any contracts bump (the drift test fails otherwise).
- The adapter decides nothing: arguments are forwarded unchanged (no SDK input validation) so every attempt reaches the gateway's decision log. Its only own answers are PERMISSION_DENIED for an unknown tool and RETRYABLE_UNAVAILABLE for an unreachable/malformed gateway, both with fixed text.
- Evidence text comes back only in `read_evidence`'s `content` field (`untrusted: true`); never echoed into descriptions or error messages.
- A description change alters agent behavior → Kunal approves the PR; note it in docs/team/handoffs/.
