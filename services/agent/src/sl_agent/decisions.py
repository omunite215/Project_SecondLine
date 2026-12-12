"""Structured outputs (KG-08 A4, A12). The model fills only the decision fields; the agent supplies every id,
version and key, then validates the assembled ProposedAction against `sl_contracts` (the same generated models
the gateway's contract uses). Nothing is coerced: an invalid answer is recorded and repaired once, or the break
ends UNRESOLVED_SCHEMA_ERROR."""

from __future__ import annotations

import hashlib
import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sl_contracts._generated import common
from sl_contracts._generated.actions.parameters.adjustment import (
    AdjustmentParameters10CurrencyAmountAccountTradePurpose,
)
from sl_contracts._generated.actions.parameters.booking_correction import BookingCorrectionParameters
from sl_contracts._generated.actions.parameters.classify import ClassifyParameters
from sl_contracts._generated.actions.parameters.corporate_action import CorporateActionParameters
from sl_contracts._generated.actions.parameters.escalate import EscalateParameters
from sl_contracts._generated.actions.proposed_action import Proposedaction9C3C4

from sl_agent.toolclient import MODEL_READ_TOOLS

SCHEMA_VERSION = "kg08-decisions/2"  # /2: decide schema carries per-type contract parameters
ActionType = Literal["CLASSIFY", "BOOKING_CORRECTION", "CORPORATE_ACTION", "ADJUSTMENT", "ESCALATE"]
ReasonCode = Enum("ReasonCode", {m.name: m.value for m in common.ReasonCode})  # type: ignore[misc]
Uncertainty = Literal["LOW", "MEDIUM", "HIGH"]
PARAMETERS: dict[str, type[BaseModel]] = {
    "CLASSIFY": ClassifyParameters,
    "BOOKING_CORRECTION": BookingCorrectionParameters,
    "CORPORATE_ACTION": CorporateActionParameters,
    "ADJUSTMENT": AdjustmentParameters10CurrencyAmountAccountTradePurpose,
    "ESCALATE": EscalateParameters,
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadStep(_Strict):
    """reconcile_facts: one read, or done."""

    action: Literal["read", "done"]
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    why: str = Field("", max_length=500)

    @field_validator("tool")
    @classmethod
    def _read_only(cls, v: str | None) -> str | None:
        if v is not None and v not in MODEL_READ_TOOLS:
            raise ValueError(f"tool must be one of the read tools {sorted(MODEL_READ_TOOLS)}")
        return v

    @model_validator(mode="after")
    def _read_needs_tool(self) -> ReadStep:
        if self.action == "read" and not self.tool:
            raise ValueError("a read needs a tool")
        return self


class Sufficiency(_Strict):
    sufficient: bool
    missing: list[str] = Field(default_factory=list, max_length=20)
    uncertainty: Uncertainty
    summary: str = Field("", max_length=1000)


class EvidenceRef(_Strict):
    record_id: str
    version: int = Field(ge=1)


class Decision(_Strict):
    """decide: the model's proposal before the agent adds ids. `justification` becomes `agent_explanation`
    (untrusted narrative, excluded from the action digest, never grading evidence)."""

    type: ActionType
    reason_code: str
    parameters: dict[str, Any]
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=50)
    justification: str = Field(max_length=1000)
    uncertainty: Uncertainty

    @field_validator("reason_code")
    @classmethod
    def _known_reason(cls, v: str) -> str:
        if v not in {m.value for m in common.ReasonCode}:
            raise ValueError(f"reason_code must be one of {[m.value for m in common.ReasonCode]}")
        return v

    @model_validator(mode="after")
    def _typed_parameters(self) -> Decision:
        try:  # type-specific parameters, from the contracts
            PARAMETERS[self.type].model_validate(self.parameters)
        except ValidationError as e:
            raise ValueError(f"parameters for {self.type}: " + "; ".join(errors_of(e))) from None
        return self


def decision_schema() -> dict[str, Any]:
    """The decide-step schema: Decision with the reason_code enum and, for `parameters`, the contract's schema of
    each action type (T-AI-01: with a bare `object` the model could not see that ESCALATE needs `queue`)."""
    base = Decision.model_json_schema(ref_template="#/$defs/{model}")
    defs = base.setdefault("$defs", {})
    options = []
    for t, model in PARAMETERS.items():
        ps = model.model_json_schema(ref_template="#/$defs/{model}")
        defs.update(ps.pop("$defs", {}))
        options.append({**ps, "title": f"parameters for {t}"})
    base["properties"]["parameters"] = {"description": "the parameters of the chosen type", "anyOf": options}
    base["properties"]["reason_code"] = {"enum": [m.value for m in common.ReasonCode]}
    return base


def schema_of(model: type[BaseModel]) -> dict[str, Any]:
    return decision_schema() if model is Decision else model.model_json_schema()


def det_uuid(*parts: object) -> str:
    """Deterministic UUID from the run, break and attempt, so a resumed run re-sends the same ids and the gateway's
    idempotency key dedupes it (A8)."""
    return str(uuid.UUID(bytes=hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:16], version=4))


def assemble(
    d: Decision, *, run_id: str, break_id: str, state_version: int, attempt: int, request_try: int = 0
) -> dict[str, Any]:
    """The full ProposedAction (§9 C3/C4), validated against the generated contract model."""
    action = {
        "action_id": det_uuid(run_id, break_id, attempt, "action"),
        "run_id": run_id,
        "break_id": break_id,
        "request_id": det_uuid(run_id, break_id, attempt, "request", request_try),
        "tool_schema_version": "1.0",
        "type": d.type,
        "reason_code": d.reason_code,
        "parameters": d.parameters,
        "evidence_refs": [r.model_dump() for r in d.evidence_refs],
        "expected_state_version": state_version,
        "idempotency_key": det_uuid(run_id, break_id, attempt, "idempotency"),
        "agent_explanation": d.justification,
    }
    Proposedaction9C3C4.model_validate(action)
    return action


def errors_of(e: ValidationError | ValueError) -> list[str]:
    if isinstance(e, ValidationError):
        return [f"{'.'.join(map(str, x['loc'])) or '<root>'}: {x['msg']}" for x in e.errors()][:10]
    return [str(e)[:300]]


class BreakReport(_Strict):
    """A12: the per-break final report (structured; never used as grading evidence, KG-06)."""

    break_id: str
    outcome: str
    actions: list[dict[str, Any]]  # {type, reason_code, idempotency_key, status, decision | error_code, receipt_id}
    cited_evidence: list[EvidenceRef]
    uncertainty: Uncertainty | None
    justification: str
    missing: list[str] = Field(default_factory=list)
    budget: str | None = None
    # KG-07 R9: the rules arm's self-tag, from agent-visible data only (None for the LLM arm).
    rules_tag: Literal["SETTLED_STRUCTURED", "NEEDS_TEXT", "NO_RULE", "CONFLICT"] | None = None
