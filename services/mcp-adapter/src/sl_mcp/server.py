"""OM-06 §10 §11 ADR-013: the MCP server. Stateless Streamable HTTP, tools only, no instructions.

Configuration is env-only and holds no secrets:
  GATEWAY_URL        gateway base URL (default http://gateway:8080)
  MCP_HOST/MCP_PORT  bind address (default 0.0.0.0:8000)
  MCP_ALLOWED_HOSTS  Host header allow-list for DNS-rebinding protection
                     (default "127.0.0.1:*,localhost:*,mcp-adapter:*")

Run: uv run --package sl-mcp python -m sl_mcp.server
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import mcp_types as types
import uvicorn
from mcp.server.lowlevel.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from sl_mcp import catalog, tools
from sl_mcp.forward import forward

GATEWAY_TIMEOUT_S = 30.0


def build_server(gateway_client: httpx.AsyncClient) -> Server[Any]:
    async def on_list_tools(ctx: Any, params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(tools.tools()))

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        request = getattr(ctx, "request", None)
        headers = {k.lower(): v for k, v in request.headers.items()} if request is not None else {}
        return await forward(gateway_client, params.name, params.arguments, headers)

    return Server(
        "second-line-tools",
        version=catalog.load()["contracts_version"],
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def _health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


def create_app(gateway_client: httpx.AsyncClient | None = None) -> Starlette:
    client = gateway_client or httpx.AsyncClient(
        base_url=os.environ.get("GATEWAY_URL", "http://gateway:8080"), timeout=GATEWAY_TIMEOUT_S
    )
    hosts = os.environ.get("MCP_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*,mcp-adapter:*").split(",")
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[h.strip() for h in hosts if h.strip()],
        allowed_origins=[f"http://{h.strip()}" for h in hosts if h.strip()],
    )
    return build_server(client).streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=security,
        custom_starlette_routes=[Route("/healthz", _health)],
    )


def main() -> None:
    uvicorn.run(create_app(), host=os.environ.get("MCP_HOST", "0.0.0.0"), port=int(os.environ.get("MCP_PORT", "8000")))  # noqa: S104 - container bind


if __name__ == "__main__":
    main()
