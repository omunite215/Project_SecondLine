"""OM-06 test harness: a real MCP server (uvicorn, Streamable HTTP) wired to an in-process fake gateway.

The fake gateway records each forwarded request and answers with whatever the test queued, so
contract tests can assert on exactly what crossed the adapter → gateway hop (ADR-013).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

REPO = Path(__file__).resolve().parents[3]
CONTRACTS = REPO / "packages" / "contracts"
GATEWAY = "http://gateway.test:8080"
RUN_ID = "3f2e1d0c-4b5a-4968-8776-655443322110"


@dataclass
class FakeGateway:
    """Records requests; replies from a queue of (status, body) or raises a transport error."""

    requests: list[httpx.Request] = field(default_factory=list)
    replies: list[tuple[int, Any] | Exception] = field(default_factory=list)

    def reply(self, status: int, body: Any) -> None:
        self.replies.append((status, body))

    def fail(self, exc: Exception) -> None:
        self.replies.append(exc)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        nxt = self.replies.pop(0) if self.replies else (500, {"unexpected": "no reply queued"})
        if isinstance(nxt, Exception):
            raise nxt
        status, body = nxt
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(status, content=raw, headers={"content-type": "application/json"})


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def mcp_url(gateway: FakeGateway) -> Iterator[str]:
    from sl_mcp.server import create_app

    client = httpx.AsyncClient(base_url=GATEWAY, transport=httpx.MockTransport(gateway.handler))
    app = create_app(gateway_client=client)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("MCP test server did not start")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    t.join(timeout=5)


Connect = Callable[..., Any]


@pytest.fixture
def connect(mcp_url: str) -> Connect:
    """`async with connect(headers={...}) as session:` gives an initialized MCP ClientSession."""

    @asynccontextmanager
    async def _connect(headers: dict[str, str] | None = None) -> AsyncGenerator[ClientSession]:
        async with (
            httpx2.AsyncClient(headers=headers or {}) as http,
            streamable_http_client(mcp_url, http_client=http) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            await session.initialize()
            yield session

    return _connect


@pytest.fixture
def contracts() -> Path:
    return CONTRACTS


@pytest.fixture
def example() -> Callable[[str], dict[str, Any]]:
    """A contract example (packages/contracts/examples/tools/<name>.json) without its x-validates tag."""

    def _example(name: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((CONTRACTS / "examples" / "tools" / f"{name}.json").read_text())
        data.pop("x-validates", None)
        return data

    return _example
