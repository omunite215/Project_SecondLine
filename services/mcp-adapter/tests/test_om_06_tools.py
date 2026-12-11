"""OM-06 §10 T-AI-01 SEC-01: what a real MCP client sees from tools/list."""

from __future__ import annotations

import re
from typing import Any

import pytest

pytestmark = pytest.mark.anyio

# §10 "Explicitly NOT agent-exposed", as name fragments that must not appear in any tool name.
NOT_EXPOSED = re.compile(
    r"sql|update_|journal|reference_data_(write|update|set)|write_reference|create_account|account_create"
    r"|oracle|truth|kafka|publish|approve|approval_decision|forge|file|shell|exec|network|fetch|http|debug|bypass"
)
# Steering language a tool description must not contain (skill rule + §10 prompt policy).
STEERING = re.compile(r"\b(always|never|must|should|ignore|you are|first call|before calling)\b", re.IGNORECASE)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _tools(connect: Any) -> dict[str, Any]:
    async with connect() as session:
        result = await session.list_tools()
        return {t.name: t for t in result.tools}


async def test_OM_06_lists_exactly_section10_tools_T_AI_01(connect: Any) -> None:
    from sl_mcp import catalog

    tools = await _tools(connect)
    assert set(tools) == set(catalog.load()["tools"])
    assert len(tools) == 19
    assert not [n for n in tools if NOT_EXPOSED.search(n)]


async def test_OM_06_annotations_follow_contract_risk(connect: Any) -> None:
    from sl_mcp import catalog

    risk = {n: t["risk"] for n, t in catalog.load()["tools"].items()}
    for name, tool in (await _tools(connect)).items():
        a = tool.annotations
        assert a is not None and tool.title, name
        assert a.open_world_hint is False, name
        if risk[name] == "read":
            assert (a.read_only_hint, a.idempotent_hint, a.destructive_hint) == (True, True, False), name
        elif risk[name] == "restricted":
            assert (a.read_only_hint, a.destructive_hint) == (False, False), name
        else:
            assert risk[name] == "high"
            assert (a.read_only_hint, a.destructive_hint) == (False, True), name


async def test_OM_06_tools_carry_contract_schemas(connect: Any) -> None:
    from sl_mcp import catalog

    cat = catalog.load()["tools"]
    for name, tool in (await _tools(connect)).items():
        assert tool.input_schema == cat[name]["input_schema"], name
        assert tool.output_schema == cat[name]["output_schema"], name


async def test_OM_06_descriptions_are_factual_and_truth_free_SEC_01(connect: Any) -> None:
    truth = re.compile(
        r"SLCANARY|truth|root.cause|allowed_outcomes|forbidden_outcomes|expected_state_delta|\bB[1-8]\b|oracle",
        re.IGNORECASE,
    )
    for name, tool in (await _tools(connect)).items():
        d = tool.description or ""
        assert 40 <= len(d) <= 1200, (name, len(d))
        assert not STEERING.search(d), (name, STEERING.search(d))
        assert not truth.search(d), (name, truth.search(d))
    assert "untrusted" in (await _tools(connect))["read_evidence"].description.lower()


async def test_OM_06_server_sends_no_instructions(mcp_url: str) -> None:
    import httpx2
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        httpx2.AsyncClient() as http,
        streamable_http_client(mcp_url, http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        init = await session.initialize()
    assert not init.instructions
    assert init.capabilities.tools is not None
    assert init.capabilities.resources is None and init.capabilities.prompts is None
