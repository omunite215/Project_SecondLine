"""Full verification (KG-12 part 2): chain + receipt signatures + signed checkpoints + anchor (ADR-018).

Order and verdicts follow the SH-08 vectors (closed set: ok, MALFORMED, UNKNOWN_KEY, BAD_SIGNATURE, HASH_MISMATCH,
LINK_BROKEN, CHECKPOINT_MISMATCH, TRUNCATED, plus part 1's UNVERIFIED_SIGNATURES):

1. the chain (chain.verify_chain): structure, hashes, links from GENESIS;
2. receipt signatures, when present, against the pinned key list (a signature without its key id is MALFORMED);
3. checkpoints in count order: each well formed, validly signed, and reached by the chain (TRUNCATED if the chain is
   shorter than `count`, CHECKPOINT_MISMATCH if the receipt at `count` isn't `last_receipt_hash`);
4. the anchor: the checkpoint file's sha256 against the git-committed digest (CHECKPOINT_MISMATCH, detail
   ANCHOR_MISMATCH).

What stays undetectable is reported in `limitations`, never as plain "verified" (T-SEC-05): receipts after the last
checkpoint, and, without an anchor, a rewrite by someone holding the signing key (A4).

Not detectable offline: a denial the ledger never receipted by design (PERMISSION_DENIED, RETRYABLE_UNAVAILABLE carry
no receipt, ReceiptWriter.NO_RECEIPT in #100). A receipted denial removed from the middle of the chain is LINK_BROKEN,
and one removed from the end is TRUNCATED once a checkpoint covers it.
"""

from __future__ import annotations

import re
from typing import Any

from sl_audit.chain import LIMITATION, PATTERNS, SIGNATURES_NOT_CHECKED, UNVERIFIED_SIGNATURES, verify_chain
from sl_audit.signed import KeyList, check_signature, verify_checkpoint

AFTER_LAST_CHECKPOINT = "undetectable_after_last_checkpoint"
NOT_ANCHORED = "checkpoint_not_anchored"
ANCHOR_MISMATCH = "ANCHOR_MISMATCH"
SIGNATURES_VERIFIED = "verified"
_UUID = re.compile(PATTERNS["uuid"])


class UsageError(ValueError):
    """The caller combined options that can't produce a meaningful verdict."""


def _checkpoint_items(doc: Any) -> list[Any] | None:
    """receipts/checkpoint_list.schema.json: {run_id, items}, non-empty, one chain_scope, strictly increasing count."""
    if not isinstance(doc, dict) or set(doc) != {"run_id", "items"}:
        return None
    run_id, items = doc["run_id"], doc["items"]
    if not isinstance(run_id, str) or _UUID.fullmatch(run_id) is None or not isinstance(items, list) or not items:
        return None
    return items


def verify(
    receipts: Any,
    *,
    keys: KeyList | None = None,
    checkpoints: Any = None,
    checkpoint_file_digest: str | None = None,
    anchor: str | None = None,
    chain_only: bool = False,
) -> dict[str, Any]:
    if checkpoints is not None and keys is None:
        raise UsageError("checkpoints need a public-key list")
    if anchor is not None and checkpoints is None:
        raise UsageError("an anchor digest needs the checkpoint file it anchors")

    base = verify_chain(receipts, chain_only=True)
    if not base["ok"]:
        return base
    hashes: list[str] = [r["receipt_hash"] for r in receipts]

    signed = [i for i, r in enumerate(receipts) if "signature" in r or "signature_key_id" in r]
    sig_status: str | None = None
    for i in signed:
        r = receipts[i]
        if "signature" not in r or "signature_key_id" not in r:
            return {"ok": False, "reason": "MALFORMED", "index": i}
    if signed and keys is not None:
        for i in signed:
            r = receipts[i]
            bad = check_signature(keys, r["signature_key_id"], r["issued_at"], r["receipt_hash"], r["signature"])
            if bad:
                return {"ok": False, **bad, "index": i}
        sig_status = SIGNATURES_VERIFIED
    elif signed and not chain_only:
        return {"ok": False, "reason": UNVERIFIED_SIGNATURES, "index": signed[0]}
    elif signed:
        sig_status = SIGNATURES_NOT_CHECKED

    if checkpoints is None:
        verdict: dict[str, Any] = {"ok": True, "verified": "chain_only", "limitation": LIMITATION}
        if sig_status:
            verdict["signatures"] = sig_status
        return verdict

    if keys is None:  # unreachable: checked at the top; keeps the type narrow without an assert
        raise UsageError("checkpoints need a public-key list")
    items = _checkpoint_items(checkpoints)
    if items is None:
        return {"ok": False, "reason": "MALFORMED", "checkpoint_index": 0}
    last = 0
    for j, cp in enumerate(items):
        bad = verify_checkpoint(cp, keys, hashes)
        if bad:
            return {"ok": False, **bad, "checkpoint_index": j}
        if cp["chain_scope"] != checkpoints["run_id"] or cp["count"] <= last:
            return {"ok": False, "reason": "MALFORMED", "checkpoint_index": j}
        last = cp["count"]

    if anchor is not None and anchor != checkpoint_file_digest:
        return {"ok": False, "reason": "CHECKPOINT_MISMATCH", "detail": ANCHOR_MISMATCH}

    limitations: list[str] = []
    if len(hashes) > last:
        limitations.append(AFTER_LAST_CHECKPOINT)
    if anchor is None:
        limitations.append(NOT_ANCHORED)
    verdict = {
        "ok": True,
        "verified": "checkpointed",
        "checkpointed_receipts": last,
        "anchored": anchor is not None,
        "limitations": limitations,
    }
    if sig_status:
        verdict["signatures"] = sig_status
    return verdict
