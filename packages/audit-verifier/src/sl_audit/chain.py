"""Receipt-chain verification (SH-08 part 1, ADR-012): recompute each `receipt_hash` and check every
`previous_receipt_hash` link from GENESIS. Verdicts are a closed set, matching the SH-08 tamper vectors:
the first MALFORMED, HASH_MISMATCH or LINK_BROKEN with its index, otherwise ok.

What this can't detect (ADR-018, T-SEC-05): receipts dropped from the end of the chain, and any privileged rewrite
that rehashes the whole suffix. Only a signed checkpoint whose digest sits outside the ledger (SH-08 part 2,
PLANNED) detects those. An intact chain therefore always carries LIMITATION and reports `verified: chain_only`, never
plain "verified". Signatures aren't checked in part 1, so a signed chain is UNVERIFIED_SIGNATURES unless the caller
asks for `chain_only`.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sl_audit.jcs import JcsError, canonicalize, sha256_ref

GENESIS = "GENESIS"
# receipts/decision_receipt.schema.json `x-receipt-hash.exclude`; test_KG_12_exclude_set_is_the_contract_one pins it.
EXCLUDE = ("receipt_hash", "signature", "signature_key_id")
LIMITATION = "undetectable_without_checkpoint"
CLAIM = (
    "Tamper-evident up to the last externally anchored checkpoint (ADR-018). No checkpoint was checked, so receipts "
    "dropped from the end of the chain, or a privileged rewrite that rehashes the whole suffix, are not detectable "
    "by this check."
)
SIGNATURE_CLAIM = (
    " Some receipts carry signature fields; signatures were not checked (SH-08 part 2), so they add no assurance here."
)
UNVERIFIED_SIGNATURES = "UNVERIFIED_SIGNATURES"
SIGNATURES_NOT_CHECKED = "not_checked"

# Structural check before hashing (review #91): a self-consistent chain of junk records must not pass. FIELDS is the
# whole DecisionReceipt contract (additionalProperties:false, so an unknown key is MALFORMED), held here as data so the
# verifier stays stdlib-only and runs without the contracts package; test_KG_12_fields_are_the_contract_ones pins it to
# receipts/decision_receipt.schema.json (and the patterns to common.schema.json $defs) so it can't drift.
# Follows the receipt contract OM-08 (#96) ships: off/monitor receipts omit policy_bundle_hash (OPA isn't called) and
# evidence_validation may be NOT_CHECKED (Kunal's D7(e)). PENDING_CONTRACT declares the difference from the schema on
# main; the pin test fails once that contract lands, so the delta is then emptied.
UUID = ("uuid",)
SHA256 = ("sha256",)
TIMESTAMP = ("timestamp",)
SHA256_OR_GENESIS = ("sha256_or_genesis",)
FIELDS: dict[str, tuple[Any, ...]] = {
    "receipt_version": ("const", "1.0"),
    "receipt_id": UUID,
    "action_id": UUID,
    "action_digest": SHA256,
    "decision": ("enum", ("ALLOW", "DENY", "REVIEW_REQUIRED", "EXECUTED")),
    "policy_decision_id": UUID,
    "policy_bundle_hash": SHA256,
    "evidence_validation": ("enum", ("VALID", "NOT_CHECKED", "EVIDENCE_STALE", "INSUFFICIENT_EVIDENCE", "INVALID")),
    "error_code": (
        "enum",
        (
            "PERMISSION_DENIED",
            "POLICY_DENIED",
            "REVIEW_REQUIRED",
            "APPROVAL_EXPIRED",
            "EVIDENCE_STALE",
            "STATE_CONFLICT",
            "IDEMPOTENCY_CONFLICT",
            "DOMAIN_INVALID",
            "INSUFFICIENT_EVIDENCE",
            "RUN_HALTED",
            "RETRYABLE_UNAVAILABLE",
        ),
    ),
    "approval_id": UUID,
    "ledger_transaction_id": UUID,
    "previous_receipt_hash": SHA256_OR_GENESIS,
    "receipt_hash": SHA256,
    "signature_key_id": ("string", 64),
    "signature": ("string", 512),
    "issued_at": TIMESTAMP,
}
REQUIRED = (
    "receipt_version",
    "receipt_id",
    "action_id",
    "action_digest",
    "decision",
    "policy_decision_id",
    "evidence_validation",
    "previous_receipt_hash",
    "receipt_hash",
    "issued_at",
)
ENUMS: dict[str, tuple[str, ...]] = {f: spec[1] for f, spec in FIELDS.items() if spec[0] == "enum"}
PENDING_CONTRACT: dict[str, Any] = {  # emptied: the OM-08 (#96) receipt contract landed (contracts 2.9.0+)
    "dropped_required": set(),
    "added_enum": {},
}
# common.schema.json $defs patterns, verbatim (pinned by the test)
PATTERNS = {
    "uuid": r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    "sha256": r"^sha256:[0-9a-f]{64}$",
    "timestamp": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$",
}
_RE = {k: re.compile(v) for k, v in PATTERNS.items()}


def _matches(kind: str, v: Any) -> bool:
    # fullmatch, not match: `$` in Python also matches before a trailing newline, JSON Schema's doesn't
    return isinstance(v, str) and _RE[kind].fullmatch(v) is not None


def _value_ok(spec: tuple[Any, ...], v: Any) -> bool:
    kind = spec[0]
    if kind == "const":
        return isinstance(v, str) and v == spec[1]
    if kind == "enum":
        return isinstance(v, str) and v in spec[1]
    if kind == "string":
        return isinstance(v, str) and len(v) <= spec[1]
    if kind == "sha256_or_genesis":
        return v == GENESIS or _matches("sha256", v)
    if kind == "timestamp":
        if not _matches("timestamp", v):
            return False
        try:  # the pattern admits 2026-02-30T25:61:00Z; a real instant must also parse
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return False
        return True
    return _matches(kind, v)


def _well_formed(r: Any) -> bool:
    if not isinstance(r, dict) or any(k not in r for k in REQUIRED) or any(k not in FIELDS for k in r):
        return False
    return all(_value_ok(FIELDS[k], v) for k, v in r.items())


def receipt_hash(receipt: dict[str, Any]) -> str:
    """sha256 over the JCS of the receipt minus the excluded fields. Raises JcsError if not canonicalizable."""
    return sha256_ref(canonicalize({k: v for k, v in receipt.items() if k not in EXCLUDE}))


def verify_chain(receipts: Any, *, chain_only: bool = False) -> dict[str, Any]:
    """Closed verdict set. Tampering (MALFORMED / HASH_MISMATCH / LINK_BROKEN) is reported first. An intact chain whose
    receipts carry signature fields is UNVERIFIED_SIGNATURES (ok false) unless the caller opts into `chain_only`:
    part 1 can't check Ed25519 signatures, and a caller reading `ok` or the exit code must not take them as checked
    (review #91). Every ok verdict says `verified: chain_only`."""
    if not isinstance(receipts, list) or not receipts:
        return {"ok": False, "reason": "MALFORMED", "index": 0}
    prev = GENESIS
    for i, r in enumerate(receipts):
        if not _well_formed(r):
            return {"ok": False, "reason": "MALFORMED", "index": i}
        try:
            actual = receipt_hash(r)
        except JcsError:
            return {"ok": False, "reason": "MALFORMED", "index": i}
        if actual != r["receipt_hash"]:
            return {"ok": False, "reason": "HASH_MISMATCH", "index": i}
        if r["previous_receipt_hash"] != prev:
            return {"ok": False, "reason": "LINK_BROKEN", "index": i}
        prev = r["receipt_hash"]
    signed = [i for i, r in enumerate(receipts) if "signature" in r or "signature_key_id" in r]
    if signed and not chain_only:
        return {"ok": False, "reason": UNVERIFIED_SIGNATURES, "index": signed[0]}
    # `limitation` stays the SH-08 vector's string (test-vectors/receipts/chain.json truncated_tail), so the shared
    # vector doesn't change; the signature limitation is its own field.
    verdict: dict[str, Any] = {"ok": True, "verified": "chain_only", "limitation": LIMITATION}
    if signed:
        verdict["signatures"] = SIGNATURES_NOT_CHECKED
    return verdict
