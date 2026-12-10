"""McpToolClient (KG-08 A10): the real backend. Calls the OM-06 adapter (`mcp-adapter:8000/mcp`, stateless
Streamable HTTP, mcp==2.3.0 per ADR-013) with the run token as a bearer credential; the adapter forwards to the
gateway unchanged, so `structured_content` is the gateway body (a receipt, a read result, or an error_response).

Fail closed: any transport or client-side failure (including the MCP client rejecting a body that drifted from
the tool's outputSchema) becomes RETRYABLE_UNAVAILABLE, which the graph retries and then ends the run on. The
token never appears in reprs, traces or errors (credentials never pass through logs)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent

from sl_agent.obs import traceparent_headers
from sl_agent.toolclient import ToolResult
from sl_agent.toolclient.errors import ERROR_STATUS


class _Session(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any: ...


SessionFactory = Callable[[], contextlib.AbstractAsyncContextManager[_Session]]


def _unavailable(tool: str, why: str) -> ToolResult:
    return ToolResult(
        tool, 503, {"error_code": "RETRYABLE_UNAVAILABLE", "message": why, "request_id": str(uuid.uuid4())}
    )


def to_result(tool: str, res: CallToolResult) -> ToolResult:
    body: Any = res.structured_content
    if body is None:  # an error result may carry the error_response only as text
        text = "".join(c.text for c in res.content if isinstance(c, TextContent))
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = None
    if not isinstance(body, dict):
        return _unavailable(tool, "malformed tool result")
    if res.is_error:
        code = str(body.get("error_code", ""))
        if code not in ERROR_STATUS:
            return _unavailable(tool, "untyped tool error")
        return ToolResult(tool, ERROR_STATUS[code], body)
    return ToolResult(tool, 202 if body.get("decision") == "REVIEW_REQUIRED" else 200, body)


class McpToolClient:
    def __init__(
        self,
        url: str,
        *,
        run_token: str,
        timeout_s: float = 30.0,
        session_factory: SessionFactory | None = None,
    ) -> None:
        self.url = url
        self._token = run_token
        self._timeout_s = timeout_s
        self._factory = session_factory or self._default_session

    def __repr__(self) -> str:
        return f"McpToolClient(url={self.url!r})"

    @contextlib.asynccontextmanager
    async def _default_session(self) -> AsyncIterator[_Session]:
        # KG-13: W3C traceparent only, so the adapter can parent its spans on this tool call. The gateway drops
        # it by design (OM-17 D4: the agent is untrusted); agent and gateway traces join on run_id.
        headers = {"Authorization": f"Bearer {self._token}", **traceparent_headers()}
        async with (
            httpx2.AsyncClient(headers=headers, timeout=self._timeout_s) as http,
            streamable_http_client(self.url, http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            yield session

    async def _acall(self, tool: str, args: dict[str, Any]) -> Any:
        async with self._factory() as session:
            return await session.call_tool(tool, args)

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        try:
            res = asyncio.run(self._acall(tool, args))
        except Exception as e:  # transport, handshake, outputSchema drift: fail closed, no detail leaked
            return _unavailable(tool, f"mcp call failed ({type(e).__name__})")
        if not isinstance(res, CallToolResult):
            return _unavailable(tool, "unexpected MCP result type")
        return to_result(tool, res)
