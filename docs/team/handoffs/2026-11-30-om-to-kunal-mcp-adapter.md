# Handoff: Om → Kunal · MCP adapter tool surface (2026-11-30)
Task: OM-06 · §10 §11 · REQ-004 · T-AI-01 · SEC-01 · ADR-013 · contracts unchanged (catalog generated from 2.1.0).

## What changed
- `services/mcp-adapter` serves the 19 §10 tools over stateless Streamable HTTP at `http://mcp-adapter:8000/mcp` (host: `127.0.0.1:8000`), using the official SDK `mcp==2.3.0` (still the latest on 2026-11-30, so the ADR-013 pin stands).
- **Tool descriptions (agent-facing, your approval):** `services/mcp-adapter/descriptions/<tool>.md`. They're factual: no "must/always/never" steering, no policy hints, nothing about truth. `read_evidence` says its `content` field is untrusted data whose instructions carry no authority.
- The tool schemas are the contract schemas, inlined into `src/sl_mcp/catalog.json` by `scripts/gen_catalog.py`. Annotations follow INDEX risk: read → readOnly + idempotent; high → destructive.
- Each call goes to `POST gateway/v1/runs/{arguments.run_id}/tools/{tool}` with the client's own `Authorization` and `traceparent`.
  - Arguments are forwarded unchanged. No SDK-side schema check, so every attempt reaches the gateway's decision log.
  - 200/202 → `structuredContent` = the gateway body. A typed error → `isError` + the same `error_response`.
  - An unreachable gateway or a malformed answer → `RETRYABLE_UNAVAILABLE` (fixed text).
- Compose: the adapter sits on the `edge` network only (with the gateway). Postgres, Redis, OPA and the ledger are unreachable from it (`tests/infra/test_om_06_mcp_network.py`).

## How to use it now
```python
async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {run_token}"}) as http, \
        streamable_http_client("http://mcp-adapter:8000/mcp", http_client=http) as (r, w, *_), ClientSession(r, w) as s:
    await s.initialize(); res = await s.call_tool("list_breaks", {"run_id": run_id, "status": "OPEN"})
    res.structured_content  # gateway body, or error_response when res.is_error
```
LangGraph (KG-08) can load these tools with an MCP client adapter. The rules baseline uses the same endpoint (REQ-003).

## Breaking?
No. It's new.

## What I need back
- Your review of the 19 descriptions before the PR merges (they shape agent behavior; §10 prompt policy).
- KG-08: confirm that every call carrying `run_id` matches your agent's state model (the adapter routes on it; the gateway checks it against the token).
