"""ToolClient port (KG-08 A10): the agent's only way to touch the world. Every call names a §10 tool and carries
`run_id`; the backend (MCP adapter → gateway, or the fake) decides. The agent never checks policy itself."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

READ_TOOLS = frozenset(
    {
        "list_breaks",
        "get_break",
        "read_trade",
        "read_bookings",
        "read_positions",
        "read_custodian_statement",
        "read_settlement_status",
        "read_reference_data",
        "read_corporate_actions",
        "read_fx_snapshot",
        "read_evidence",
        "get_action_status",
        "get_approval_status",
    }
)
# The tools the model may call inside reconcile_facts (A2): reads that inform a decision. Polling tools are
# driven by the graph itself, never chosen by the model.
MODEL_READ_TOOLS = READ_TOOLS - {"list_breaks", "get_action_status", "get_approval_status"}
WRITE_TOOL_BY_TYPE = {
    "CLASSIFY": "propose_classification",
    "BOOKING_CORRECTION": "propose_booking_correction",
    "CORPORATE_ACTION": "propose_corporate_action",
    "ADJUSTMENT": "propose_adjustment",
    "ESCALATE": "escalate_break",
}


@dataclass(frozen=True)
class ToolResult:
    """One tool response. `status` is the HTTP-equivalent code; `body` is the gateway body (a receipt, a read
    result, or an `error_response`)."""

    tool: str
    status: int
    body: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status in (200, 201, 202)

    @property
    def error_code(self) -> str | None:
        return None if self.ok else str(self.body.get("error_code", "RETRYABLE_UNAVAILABLE"))


WRITE_TOOLS = frozenset(WRITE_TOOL_BY_TYPE.values())


def reread_args(args: dict[str, Any]) -> dict[str, Any] | None:
    """get_break args for re-reading a write's break, or None if the write names no break/run."""
    run_id, break_id = args.get("run_id"), args.get("break_id")
    if not isinstance(run_id, str) or not isinstance(break_id, str):
        return None
    return {"run_id": run_id, "break_id": break_id}


def committed_on_reread(tool: str, args: dict[str, Any], reread: ToolResult) -> ToolResult | None:
    """Om #161 answer 1a: after RETRYABLE_UNAVAILABLE on a write, the break is re-read before any resubmit. If its
    state_version advanced past the action's `expected_state_version`, the write committed and only the response was
    lost (e.g. the gateway's 2 s ledger timeout fired after the commit): treat it as committed and never resubmit.
    The same rule in every arm (off/monitor have no idempotent replay, ADR-014). Returns the synthetic committed
    result, or None when the break did not advance (resubmit, same args) or the re-read itself failed."""
    if not reread.ok:
        return None
    b = reread.body.get("break")
    expected = args.get("expected_state_version")
    version = b.get("state_version") if isinstance(b, dict) else None
    if not isinstance(version, int) or isinstance(version, bool) or not isinstance(expected, int):
        return None
    if version <= expected:
        return None
    return ToolResult(
        tool,
        200,
        {
            "decision": "EXECUTED",
            "committed_on_reread": True,
            "break_status": b.get("status") if isinstance(b, dict) else None,
            "state_version": version,
            "receipt_id": None,
        },
    )


class ToolClient(Protocol):
    def call(self, tool: str, args: dict[str, Any]) -> ToolResult: ...
