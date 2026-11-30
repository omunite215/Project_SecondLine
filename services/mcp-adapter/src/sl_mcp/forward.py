"""OM-06 §10 §11 ADR-013: forward one tool call to the gateway and relay its answer.

The adapter decides nothing. The client's arguments go to `POST /v1/runs/{run_id}/tools/{tool}` exactly
as sent (no coercion, no schema check), with the client's own `Authorization` and `traceparent`. The
gateway authorizes and logs every attempt; its typed answer comes back unchanged.

Only two answers are made here, both typed codes from packages/contracts/errors.json, and neither echoes
upstream text: an unknown tool name (PERMISSION_DENIED, never forwarded), and a gateway that can't be
reached or doesn't answer with a contract-shaped body (RETRYABLE_UNAVAILABLE).
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import httpx
from mcp_types import CallToolResult, TextContent

from sl_mcp import catalog

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # fullmatch: no trailing \n
# A run_id that isn't a UUID can't be routed; the nil UUID never matches a token, so the gateway denies
# and logs it like any other mismatch (and nothing the client sends can alter the path).
_UNROUTABLE_RUN = "00000000-0000-0000-0000-000000000000"
_FORWARDED_HEADERS = ("authorization", "traceparent", "tracestate")


def _result(body: dict[str, Any], *, is_error: bool, raw: str | None = None) -> CallToolResult:
    # Relayed gateway answers keep their exact bytes in the text block (no float round-trip, golden rule 3).
    text = raw if raw is not None else json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=body, is_error=is_error)


def adapter_error(code: str, message: str) -> CallToolResult:
    return _result({"error_code": code, "message": message, "request_id": str(uuid.uuid4())}, is_error=True)


def _unavailable() -> CallToolResult:
    return adapter_error("RETRYABLE_UNAVAILABLE", "The tool service is unavailable; retry later.")


def _is_error_response(body: Any) -> bool:
    return (
        isinstance(body, dict)
        and body.get("error_code") in catalog.load()["error_codes"]
        and isinstance(body.get("message"), str)
        and isinstance(body.get("request_id"), str)
    )


def route(tool: str, arguments: dict[str, Any]) -> str:
    run = arguments.get("run_id")
    run_segment = run if isinstance(run, str) and _UUID.fullmatch(run) else _UNROUTABLE_RUN
    return f"/v1/runs/{run_segment}/tools/{tool}"


async def forward(
    client: httpx.AsyncClient, tool: str, arguments: dict[str, Any] | None, inbound_headers: dict[str, str]
) -> CallToolResult:
    if tool not in catalog.load()["tools"]:
        return adapter_error("PERMISSION_DENIED", "Unknown tool.")
    args = arguments or {}
    headers = {"content-type": "application/json", "accept": "application/json"}
    headers |= {h: inbound_headers[h] for h in _FORWARDED_HEADERS if h in inbound_headers}
    try:
        resp = await client.post(route(tool, args), content=json.dumps(args, ensure_ascii=False), headers=headers)
        body = resp.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):  # InvalidURL is not an HTTPError
        return _unavailable()
    if resp.status_code in (200, 202) and isinstance(body, dict):
        return _result(body, is_error=False, raw=resp.text)
    if 400 <= resp.status_code < 600 and _is_error_response(body):
        return _result(body, is_error=True, raw=resp.text)
    return _unavailable()
