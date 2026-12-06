"""Receipt-chain verification (SH-08 part 1, ADR-012): recompute each `receipt_hash` and check every
`previous_receipt_hash` link from GENESIS. Verdicts are a closed set, matching the SH-08 tamper vectors:
the first MALFORMED, HASH_MISMATCH or LINK_BROKEN with its index, otherwise ok.

What this can't detect (ADR-018, T-SEC-05): receipts dropped from the end of the chain, and any privileged rewrite
that rehashes the whole suffix. Only a signed checkpoint whose digest sits outside the ledger (SH-08 part 2,
PLANNED) detects those. An intact chain therefore always carries LIMITATION and is never reported as "verified".
"""

from __future__ import annotations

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


def receipt_hash(receipt: dict[str, Any]) -> str:
    """sha256 over the JCS of the receipt minus the excluded fields. Raises JcsError if not canonicalizable."""
    return sha256_ref(canonicalize({k: v for k, v in receipt.items() if k not in EXCLUDE}))


def verify_chain(receipts: Any) -> dict[str, Any]:
    if not isinstance(receipts, list) or not receipts:
        return {"ok": False, "reason": "MALFORMED", "index": 0}
    prev = GENESIS
    for i, r in enumerate(receipts):
        if not (
            isinstance(r, dict)
            and isinstance(r.get("receipt_hash"), str)
            and isinstance(r.get("previous_receipt_hash"), str)
        ):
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
    return {"ok": True, "limitation": LIMITATION}
