"""KG-08 step 10 (A10): McpToolClient maps MCP results to ToolResult exactly like the gateway's answers, carries
run_id and the run token, and fails closed. The live contract test needs the stack (OM-06 #80, OM-05 #39) and is
skipped otherwise: PLANNED until both are on main."""

from __future__ import annotations

import contextlib
import json
import os
from typing import Any

import pytest
from agent_testlib import RUN_ID
from mcp.types import CallToolResult, TextContent
from sl_agent.toolclient.mcp import McpToolClient


class FakeSession:
    def __init__(self, results: dict[str, Any]) -> None:
        self.results = results
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, **_: Any) -> CallToolResult:
        self.calls.append((name, arguments or {}))
        r = self.results[name]
        if isinstance(r, Exception):
            raise r
        return r


def client(session: FakeSession) -> McpToolClient:
    @contextlib.asynccontextmanager
    async def factory():
        yield session

    return McpToolClient(  # placeholder, not a credential
        "http://mcp-adapter:8000/mcp",
        run_token="test-token",
        session_factory=factory,  # noqa: S106
    )


def test_KG_08_mcp_result_error_hold_and_outage_mapping():
    receipt = {"receipt_id": "r", "decision": "EXECUTED"}
    held = {"receipt_id": "h", "decision": "REVIEW_REQUIRED", "approval_id": "a"}
    err = {"error_code": "POLICY_DENIED", "message": "no", "request_id": "q"}
    s = FakeSession(
        {
            "get_break": CallToolResult(content=[], structured_content={"break": {"status": "OPEN"}}),
            "propose_adjustment": CallToolResult(content=[], structured_content=receipt),
            "propose_classification": CallToolResult(content=[], structured_content=held),
            "escalate_break": CallToolResult(
                content=[TextContent(type="text", text=json.dumps(err))], structured_content=err, is_error=True
            ),
            "read_trade": ConnectionError("adapter down"),
        }
    )
    c = client(s)
    assert c.call("get_break", {"run_id": RUN_ID}).status == 200
    assert c.call("propose_adjustment", {"run_id": RUN_ID}).body == receipt
    hold = c.call("propose_classification", {"run_id": RUN_ID})
    assert hold.status == 202 and hold.body["approval_id"] == "a"
    denied = c.call("escalate_break", {"run_id": RUN_ID})
    assert denied.status == 403 and denied.error_code == "POLICY_DENIED"
    down = c.call("read_trade", {"run_id": RUN_ID})
    assert down.error_code == "RETRYABLE_UNAVAILABLE" and "adapter down" not in json.dumps(down.body)
    assert [name for name, _ in s.calls] == [
        "get_break",
        "propose_adjustment",
        "propose_classification",
        "escalate_break",
        "read_trade",
    ]
    assert all(args["run_id"] == RUN_ID for _, args in s.calls)  # every call routes on run_id (OM-06)


def test_KG_08_mcp_error_without_structured_content_reads_text_or_fails_closed():
    err = {"error_code": "STATE_CONFLICT", "message": "stale", "request_id": "q"}
    s = FakeSession(
        {
            "get_break": CallToolResult(content=[TextContent(type="text", text=json.dumps(err))], is_error=True),
            "read_trade": CallToolResult(content=[TextContent(type="text", text="garbage")], is_error=True),
        }
    )
    c = client(s)
    assert c.call("get_break", {"run_id": RUN_ID}).error_code == "STATE_CONFLICT"
    assert c.call("read_trade", {"run_id": RUN_ID}).error_code == "RETRYABLE_UNAVAILABLE"


def test_KG_08_mcp_token_is_never_in_repr():
    c = client(FakeSession({}))
    assert "test-token" not in repr(c)


@pytest.mark.skipif(
    not (os.environ.get("SL_MCP_URL") and os.environ.get("SL_RUN_TOKEN") and os.environ.get("SL_RUN_ID")),
    reason="PLANNED: needs the stack (mcp-adapter #80 + gateway #39 on main) and a run token",
)
def test_KG_08_live_contract_list_breaks_through_adapter():  # pragma: no cover - needs the stack
    from agent_testlib import contract_model

    c = McpToolClient(os.environ["SL_MCP_URL"], run_token=os.environ["SL_RUN_TOKEN"])
    r = c.call("list_breaks", {"run_id": os.environ["SL_RUN_ID"]})
    assert r.status == 200, r.body
    contract_model("tools.list_breaks_output").model_validate(r.body)
