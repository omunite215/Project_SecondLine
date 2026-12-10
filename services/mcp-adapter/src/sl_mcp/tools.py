"""OM-06 §10: the MCP tool list, one tool per §10 tool, built from catalog.json.

Annotations follow the contract risk class (packages/contracts/tools/INDEX.json). They are hints for the
MCP host only; enforcement lives in the gateway and ledger (ADR-013).
"""

from __future__ import annotations

from functools import cache

from mcp_types import Tool, ToolAnnotations

from sl_mcp import catalog

_HINTS: dict[str, dict[str, bool]] = {
    "read": {"read_only_hint": True, "idempotent_hint": True, "destructive_hint": False},
    "restricted": {"read_only_hint": False, "idempotent_hint": False, "destructive_hint": False},
    "high": {"read_only_hint": False, "idempotent_hint": False, "destructive_hint": True},
}


def _title(name: str) -> str:
    return name.replace("_", " ").capitalize()


@cache
def tools() -> tuple[Tool, ...]:
    out = []
    for name, entry in catalog.load()["tools"].items():
        title = _title(name)
        out.append(
            Tool(
                name=name,
                title=title,
                description=entry["description"],
                input_schema=entry["input_schema"],
                output_schema=entry["output_schema"],
                annotations=ToolAnnotations(title=title, open_world_hint=False, **_HINTS[entry["risk"]]),
            )
        )
    return tuple(out)


def names() -> frozenset[str]:
    return frozenset(t.name for t in tools())
