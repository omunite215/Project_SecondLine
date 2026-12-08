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


class ToolClient(Protocol):
    def call(self, tool: str, args: dict[str, Any]) -> ToolResult: ...
