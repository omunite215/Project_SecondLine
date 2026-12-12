"""KG-08 follow-up from SH-07's live runs: a local model added undeclared keys to `read_evidence`, every call hit
the adapter's `additionalProperties: false` (422) and the reads were wasted. Before a model-chosen read, the agent
keeps only the keys the tool contract declares; it never invents a missing field and never changes a value."""

from __future__ import annotations

import json
from typing import Any

import pytest
from agent_testlib import RUN_ID, contract_model
from pydantic import ValidationError
from sl_agent.toolclient import MODEL_READ_TOOLS, ToolResult, argschema
from sl_agent.toolclient.fake import FakeToolClient, error
from test_kg_08_graph import DONE, SUFFICIENT, adjustment, brk, go


def strict_adapter(fake: FakeToolClient, tool: str, args: dict[str, Any]) -> ToolResult | None:
    """Like the OM-06 adapter: validate the input against the contract model (extra='forbid') before forwarding."""
    if tool not in MODEL_READ_TOOLS:
        return None
    try:
        contract_model(f"tools.{tool}_input").model_validate(args)
    except ValidationError:
        return error(tool, "DOMAIN_INVALID", "input does not match the tool schema")
    return None


def read_with(args: dict[str, Any]) -> dict[str, Any]:
    return {"action": "read", "tool": "read_evidence", "args": args, "why": "confirm the amount"}


def evidence_reads(tools: FakeToolClient) -> list[dict[str, Any]]:
    return [a for t, a in tools.calls if t == "read_evidence"]


def test_KG_08_every_model_read_tool_has_a_declared_input_contract():
    for tool in sorted(MODEL_READ_TOOLS):
        keys = argschema.declared_keys(tool)
        assert keys is not None and "run_id" in keys, tool


def test_KG_08_unknown_keys_are_dropped_and_the_read_succeeds(bundle):
    rid = brk(bundle)["evidence_ids"][0]
    noisy = read_with({"record_id": rid, "limit": 5, "reason": "check memo"})
    tools = FakeToolClient(bundle, RUN_ID, read_script=strict_adapter)
    result, tools, _ = go(bundle, [noisy, DONE, SUFFICIENT, adjustment(bundle)], tools=tools)
    [call] = evidence_reads(tools)
    assert call == {"record_id": rid, "run_id": RUN_ID}
    [fact] = [f for f in result.trace if f["kind"] == "tool" and f["tool"] == "read_evidence"]
    assert fact["status"] == 200
    assert result.reports[0]["outcome"] == "RESOLVED"


def test_KG_08_sanitized_trace_lists_key_names_never_values(bundle):
    rid = brk(bundle)["evidence_ids"][0]
    marker_value = "VALUE-MUST-NOT-APPEAR"
    noisy = read_with({"record_id": rid, "zeta": marker_value, "alpha": 1})
    tools = FakeToolClient(bundle, RUN_ID, read_script=strict_adapter)
    result, _, _ = go(bundle, [noisy, DONE, SUFFICIENT, adjustment(bundle)], tools=tools)
    [ev] = [e for e in result.trace if e["kind"] == "args_sanitized"]
    assert ev["tool"] == "read_evidence" and ev["dropped"] == ["alpha", "zeta"]
    assert marker_value not in json.dumps(ev)


def test_KG_08_no_sanitized_event_when_args_are_clean(bundle):
    rid = brk(bundle)["evidence_ids"][0]
    tools = FakeToolClient(bundle, RUN_ID, read_script=strict_adapter)
    result, _, _ = go(bundle, [read_with({"record_id": rid}), DONE, SUFFICIENT, adjustment(bundle)], tools=tools)
    assert not [e for e in result.trace if e["kind"] == "args_sanitized"]


def test_KG_08_missing_required_field_is_not_invented_and_still_refused(bundle):
    tools = FakeToolClient(bundle, RUN_ID, read_script=strict_adapter)
    result, tools, _ = go(bundle, [read_with({"limit": 5}), DONE, SUFFICIENT, adjustment(bundle)], tools=tools)
    [call] = evidence_reads(tools)
    assert call == {"run_id": RUN_ID}  # nothing invented: no record_id appeared
    [fact] = [f for f in result.trace if f["kind"] == "tool" and f["tool"] == "read_evidence"]
    assert fact["error_code"] == "DOMAIN_INVALID"


def test_KG_08_values_are_passed_through_unchanged():
    # A wrong-typed value is not coerced; the adapter refuses it exactly as before.
    kept, dropped = argschema.project("read_evidence", {"record_id": 12345, "extra": "x"})
    assert kept == {"record_id": 12345} and dropped == ["extra"]


def test_KG_08_unknown_tool_contract_leaves_args_untouched():
    args = {"a": 1, "b": 2}
    assert argschema.project("no_such_tool", args) == (args, [])


@pytest.mark.parametrize("n", [25])
def test_KG_08_dropped_names_are_capped_for_traces(n):
    args = {"record_id": "evi_abcdefgh", **{f"k{i:02d}" + "x" * 100: i for i in range(n)}}
    _, dropped = argschema.project("read_evidence", args)
    assert len(dropped) == argschema.MAX_DROPPED_NAMES
    assert all(len(d) <= argschema.MAX_NAME_CHARS for d in dropped)
