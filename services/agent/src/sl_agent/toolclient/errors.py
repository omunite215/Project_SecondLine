"""Typed gateway error codes and their HTTP statuses (contracts `errors.json`, review #90).

The codes are the contract enum (`sl_contracts` ErrorCode); importing this module fails if they drift. The
statuses come from packages/contracts/errors.json, which isn't shipped in the agent image, so they're copied here
and `test_KG_08_error_statuses_match_the_contract` pins them to the file."""

from __future__ import annotations

from sl_contracts._generated.error_response import ErrorCode

ERROR_STATUS: dict[str, int] = {
    "PERMISSION_DENIED": 403,
    "POLICY_DENIED": 403,
    "REVIEW_REQUIRED": 202,
    "APPROVAL_EXPIRED": 409,
    "EVIDENCE_STALE": 409,
    "STATE_CONFLICT": 409,
    "IDEMPOTENCY_CONFLICT": 409,
    "DOMAIN_INVALID": 422,
    "INSUFFICIENT_EVIDENCE": 422,
    "RUN_HALTED": 423,
    "RETRYABLE_UNAVAILABLE": 503,
}

if set(ERROR_STATUS) != {c.value for c in ErrorCode}:  # pragma: no cover - contract drift, fail at import
    raise ImportError("sl_agent ERROR_STATUS is out of sync with the contracts ErrorCode enum")
