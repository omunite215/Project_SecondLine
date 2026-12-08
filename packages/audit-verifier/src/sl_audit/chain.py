"""Receipt-chain verification (SH-08 part 1, ADR-012): recompute each `receipt_hash` and check every
`previous_receipt_hash` link from GENESIS. Verdicts are a closed set, matching the SH-08 tamper vectors:
the first MALFORMED, HASH_MISMATCH or LINK_BROKEN with its index, otherwise ok.

What this can't detect (ADR-018, T-SEC-05): receipts dropped from the end of the chain, and any privileged rewrite
that rehashes the whole suffix. Only a signed checkpoint whose digest sits outside the ledger (SH-08 part 2,
PLANNED) detects those. An intact chain therefore always carries LIMITATION and is never reported as "verified".
"""

from __future__ import annotations

import re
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

# Structural check before hashing (review #91): a self-consistent chain of junk records must not pass.
# Follows the receipt contract OM-08 (#96) ships: off/monitor receipts omit policy_bundle_hash (OPA isn't called) and
# evidence_validation may be NOT_CHECKED (Kunal's D7(e)). PENDING_CONTRACT declares the difference from the schema on
# main; test_KG_12_required_and_enums_are_the_contract_ones_modulo_the_declared_pending_delta pins it, and fails once
# that contract lands, so the delta is then emptied.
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
ENUMS: dict[str, tuple[str, ...]] = {
    "decision": ("ALLOW", "DENY", "REVIEW_REQUIRED", "EXECUTED"),
    "evidence_validation": ("VALID", "NOT_CHECKED", "EVIDENCE_STALE", "INSUFFICIENT_EVIDENCE", "INVALID"),
}
PENDING_CONTRACT: dict[str, Any] = {
    "dropped_required": {"policy_bundle_hash"},
    "added_enum": {"evidence_validation": {"NOT_CHECKED"}},
}
_SHA256_REF = re.compile(r"^sha256:[0-9a-f]{64}$")
_HASH_FIELDS = ("action_digest", "receipt_hash", "policy_bundle_hash")  # policy_bundle_hash only when present


def _well_formed(r: Any) -> bool:
    if not isinstance(r, dict) or any(k not in r for k in REQUIRED):
        return False
    if any(r[f] not in values for f, values in ENUMS.items()):
        return False
    if any(f in r and not (isinstance(r[f], str) and _SHA256_REF.match(r[f])) for f in _HASH_FIELDS):
        return False
    prev = r["previous_receipt_hash"]
    return isinstance(prev, str) and (prev == GENESIS or bool(_SHA256_REF.match(prev)))


def receipt_hash(receipt: dict[str, Any]) -> str:
    """sha256 over the JCS of the receipt minus the excluded fields. Raises JcsError if not canonicalizable."""
    return sha256_ref(canonicalize({k: v for k, v in receipt.items() if k not in EXCLUDE}))


def verify_chain(receipts: Any) -> dict[str, Any]:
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
    verdict: dict[str, Any] = {"ok": True, "limitation": LIMITATION}
    if any("signature" in r or "signature_key_id" in r for r in receipts):
        verdict["signatures"] = "not_checked"  # review #91: never let a present signature read as checked
    return verdict
