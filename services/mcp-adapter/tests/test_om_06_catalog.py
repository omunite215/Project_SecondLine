"""OM-06 §10 REQ-004 SEC-01: the generated tool catalog is complete, self-contained and truth-free."""

from __future__ import annotations

import json
import re
from pathlib import Path

from sl_mcp import catalog

# The §10 table, verbatim (docs/spec/sections/10-tool-catalog-and-llm-workflow.md).
SECTION_10 = {
    "list_breaks", "get_break", "read_trade", "read_bookings", "read_positions",
    "read_custodian_statement", "read_settlement_status", "read_reference_data",
    "read_corporate_actions", "read_fx_snapshot", "read_evidence",
    "request_counterparty_clarification", "propose_classification", "propose_booking_correction",
    "propose_corporate_action", "propose_adjustment", "escalate_break",
    "get_action_status", "get_approval_status",
}  # fmt: skip

TRUTH_PATTERNS = re.compile(
    r"SLCANARY|truth_ref|\broot_cause\b|allowed_outcomes|forbidden_outcomes|expected_state_delta"
    r"|required_evidence_ids|\bbreak_type\b|\bB[1-8]_[A-Z][A-Z_]+\b",
    re.IGNORECASE,
)


def _refs(node: object) -> list[str]:
    if isinstance(node, dict):
        out = [node["$ref"]] if "$ref" in node else []
        for v in node.values():
            out += _refs(v)
        return out
    if isinstance(node, list):
        return [r for v in node for r in _refs(v)]
    return []


def test_OM_06_catalog_matches_contract_index_and_section10(contracts: Path) -> None:
    index = json.loads((contracts / "tools" / "INDEX.json").read_text())["tools"]
    tools = catalog.load()["tools"]
    assert set(tools) == set(index) == SECTION_10
    assert {name: t["risk"] for name, t in tools.items()} == {n: t["risk"] for n, t in index.items()}


def test_OM_06_catalog_is_fresh(contracts: Path) -> None:
    """The committed catalog.json equals a rebuild from packages/contracts (run scripts/gen_catalog.py)."""
    assert catalog.build(contracts) == catalog.load()


def test_OM_06_catalog_schemas_are_self_contained() -> None:
    for name, tool in catalog.load()["tools"].items():
        for side in ("input_schema", "output_schema"):
            schema = tool[side]
            assert schema.get("type") == "object" or "allOf" in schema, (name, side)
            for ref in _refs(schema):
                assert ref.startswith("#/$defs/"), f"{name}.{side} has external $ref {ref}"
                assert ref.removeprefix("#/$defs/") in schema.get("$defs", {}), f"{name}.{side}: {ref} unresolved"


def test_OM_06_catalog_carries_no_truth_shape_SEC_01() -> None:
    text = json.dumps(catalog.load())
    assert not TRUTH_PATTERNS.search(text), TRUTH_PATTERNS.search(text)


def test_OM_06_every_input_requires_run_id() -> None:
    """forward.py routes on arguments.run_id; the gateway checks it against the token (ADR-013)."""
    for name, tool in catalog.load()["tools"].items():
        schema = tool["input_schema"]
        required = set(schema.get("required", []))
        for part in schema.get("allOf", []):
            required |= set(part.get("required", []))
            ref = part.get("$ref", "")
            if ref:
                required |= set(schema["$defs"][ref.removeprefix("#/$defs/")].get("required", []))
        assert "run_id" in required, name
