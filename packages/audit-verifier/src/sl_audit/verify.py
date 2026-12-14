"""Full verification (KG-12 part 2): chain + receipt signatures + signed checkpoints + anchor (ADR-018).

Order and verdicts follow the SH-08 vectors (closed set: ok, MALFORMED, UNKNOWN_KEY, BAD_SIGNATURE, HASH_MISMATCH,
LINK_BROKEN, CHECKPOINT_MISMATCH, TRUNCATED, plus part 1's UNVERIFIED_SIGNATURES):

1. the chain (chain.verify_chain): structure, hashes, links from GENESIS;
2. receipt signatures, when present, against the pinned key list (a signature without its key id is MALFORMED);
3. checkpoints in count order: each well formed, validly signed, and reached by the chain (TRUNCATED if the chain is
   shorter than `count`, CHECKPOINT_MISMATCH if the receipt at `count` isn't `last_receipt_hash`);
4. anchors (ADR-018 Addendum A): every verified checkpoint must be byte-identical to the anchor file the ledger
   wrote right after commit, `<anchor dir>/<run_id>/<count>.json` = JCS(checkpoint) + "\n" (CheckpointWriter, #100).
   A missing file is CHECKPOINT_MISMATCH detail ANCHOR_MISSING, different bytes detail ANCHOR_MISMATCH. The anchor
   directory is the source of truth for which checkpoints exist: an anchored count the export left out, or one above
   the chain length, is TRUNCATED detail ANCHOR_NOT_IN_EXPORT (A3: rows deleted from the DB before the export).

Also checked: `sign-each` is one ledger-wide setting, so if any receipt is signed every receipt must be
(MALFORMED, detail UNSIGNED_IN_SIGNED_CHAIN): signatures sit outside receipt_hash, and stripping them from rewritten
receipts after the last checkpoint must not still read as `signatures: verified`. A given `run_id` must equal the
checkpoint export's run_id (MALFORMED, detail RUN_ID_MISMATCH), so another run's valid export can't stand in.

What stays undetectable is reported in `limitations`, never as plain "verified" (T-SEC-05): receipts after the last
checkpoint; without anchors, a re-signing by someone holding the signing key (A4); without a run_id, which run the
export belongs to; and a run with no checkpoint yet (fewer than 50 receipts) is chain_only.

Missing denials (ADR-018 Addendum A, against the OM-32 decision-log export, #187): `cross_check_denials`. Every
decision-log DENY that carries an `action_digest` and an `error_code` outside NO_RECEIPT needs a DENY receipt for its
`action_id` with the same digest (TRUNCATED, detail MISSING_DENY_RECEIPT; a different digest is HASH_MISMATCH, detail
DENY_DIGEST_MISMATCH), and every DENY receipt needs a decision-log DENY for its `action_id` (MALFORMED, detail
ORPHAN_DENY_RECEIPT). The one exception the ADR allows: a ledger refusal (`stage: ledger`) whose best-effort receipt
write was lost (an AUDIT log line) is counted as a limitation, not a failure. Without an export the denials are not
cross-checked, and the verdict says so (`denials: not_checked`). Every export item must be a `decision_log_entry` with
seq (stdlib copy of the contract in DECISION_FIELDS, pinned by a test), dense from 1, all one run_id; else MALFORMED
detail `DECISION_LOG: ...`. The verdict states `decision_entries: n` and always carries `decision_log_tail_unbound`
(a JSONL has no next_after_seq, so a cut tail is invisible), plus `decision_log_run_not_bound` without a run_id.
`history_incomplete` is a page flag only; `make export-decisions` refuses such an export before writing the file.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from sl_audit.chain import (
    LIMITATION,
    PATTERNS,
    SIGNATURES_NOT_CHECKED,
    UNVERIFIED_SIGNATURES,
    _value_ok,
    verify_chain,
)
from sl_audit.signed import KeyList, anchor_bytes, check_signature, verify_checkpoint

AFTER_LAST_CHECKPOINT = "undetectable_after_last_checkpoint"
NOT_ANCHORED = "checkpoint_not_anchored"
RUN_NOT_BOUND = "run_id_not_checked"
NO_CHECKPOINT_YET = "no_checkpoint_exported"
ANCHOR_MISMATCH = "ANCHOR_MISMATCH"
ANCHOR_MISSING = "ANCHOR_MISSING"
ANCHOR_NOT_IN_EXPORT = "ANCHOR_NOT_IN_EXPORT"
UNSIGNED_IN_SIGNED_CHAIN = "UNSIGNED_IN_SIGNED_CHAIN"
RUN_ID_MISMATCH = "RUN_ID_MISMATCH"
SIGNATURES_VERIFIED = "verified"
_UUID = re.compile(PATTERNS["uuid"])


class UsageError(ValueError):
    """The caller combined options that can't produce a meaningful verdict."""


def _checkpoint_items(doc: Any) -> list[Any] | None:
    """receipts/checkpoint_list.schema.json: {run_id, items}; items may be empty (no minItems: a run under 50
    receipts has no checkpoint yet). One chain_scope and strictly increasing count are checked by the caller."""
    if not isinstance(doc, dict) or set(doc) != {"run_id", "items"}:
        return None
    run_id, items = doc["run_id"], doc["items"]
    if not isinstance(run_id, str) or _UUID.fullmatch(run_id) is None or not isinstance(items, list):
        return None
    return items


def verify(
    receipts: Any,
    *,
    keys: KeyList | None = None,
    checkpoints: Any = None,
    anchors: Mapping[int, bytes | None] | None = None,
    run_id: str | None = None,
    chain_only: bool = False,
) -> dict[str, Any]:
    """`anchors` maps a checkpoint count to the bytes of its anchor file, or None when that file is missing. It must
    hold every anchor file in the run's anchor directory, not only the counts the export lists."""
    if checkpoints is not None and keys is None:
        raise UsageError("checkpoints need a public-key list")
    if anchors is not None and checkpoints is None:
        raise UsageError("anchor files need the checkpoints they anchor")
    if run_id is not None and (checkpoints is None or _UUID.fullmatch(run_id) is None):
        raise UsageError("run_id must be a uuid and needs the checkpoint export to bind it to")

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
    if signed and len(signed) != len(receipts):
        first = next(i for i in range(len(receipts)) if i not in set(signed))
        return {"ok": False, "reason": "MALFORMED", "detail": UNSIGNED_IN_SIGNED_CHAIN, "index": first}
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
    if run_id is not None and checkpoints["run_id"] != run_id:
        return {"ok": False, "reason": "MALFORMED", "detail": RUN_ID_MISMATCH}
    if anchors is not None:
        exported = {cp["count"] for cp in items if isinstance(cp, dict) and isinstance(cp.get("count"), int)}
        for count in sorted(c for c, data in anchors.items() if data is not None):
            if count not in exported or count > len(hashes):
                return {"ok": False, "reason": "TRUNCATED", "detail": ANCHOR_NOT_IN_EXPORT, "anchored_count": count}
    if not items:
        verdict = {"ok": True, "verified": "chain_only", "limitation": LIMITATION, "limitations": [NO_CHECKPOINT_YET]}
        if run_id is None:
            verdict["limitations"].append(RUN_NOT_BOUND)
        if sig_status:
            verdict["signatures"] = sig_status
        return verdict
    last = 0
    for j, cp in enumerate(items):
        bad = verify_checkpoint(cp, keys, hashes)
        if bad:
            return {"ok": False, **bad, "checkpoint_index": j}
        if cp["chain_scope"] != checkpoints["run_id"] or cp["count"] <= last:
            return {"ok": False, "reason": "MALFORMED", "checkpoint_index": j}
        last = cp["count"]

    if anchors is not None:
        for j, cp in enumerate(items):
            data = anchors.get(cp["count"])
            if data is None:
                return {"ok": False, "reason": "CHECKPOINT_MISMATCH", "detail": ANCHOR_MISSING, "checkpoint_index": j}
            if data != anchor_bytes(cp):
                return {"ok": False, "reason": "CHECKPOINT_MISMATCH", "detail": ANCHOR_MISMATCH, "checkpoint_index": j}

    limitations: list[str] = []
    if len(hashes) > last:
        limitations.append(AFTER_LAST_CHECKPOINT)
    if anchors is None:
        limitations.append(NOT_ANCHORED)
    if run_id is None:
        limitations.append(RUN_NOT_BOUND)
    verdict = {
        "ok": True,
        "verified": "checkpointed",
        "checkpointed_receipts": last,
        "anchored": anchors is not None,
        "limitations": limitations,
    }
    if sig_status:
        verdict["signatures"] = sig_status
    return verdict


NO_RECEIPT = frozenset({"PERMISSION_DENIED", "RETRYABLE_UNAVAILABLE"})  # ReceiptWriter.NO_RECEIPT (ADR-018)
MISSING_DENY_RECEIPT = "MISSING_DENY_RECEIPT"
ORPHAN_DENY_RECEIPT = "ORPHAN_DENY_RECEIPT"
DENY_DIGEST_MISMATCH = "DENY_DIGEST_MISMATCH"
LEDGER_REFUSAL_UNRECEIPTED = "ledger_refusal_receipt_missing"  # ADR-018: a lost best-effort write (AUDIT line)


DECISION_LOG_RUN_NOT_BOUND = "decision_log_run_not_bound"  # no --run-id: one run, but which one isn't shown
DECISION_LOG_TAIL_UNBOUND = "decision_log_tail_unbound"  # a JSONL carries no next_after_seq: a cut tail is invisible

# runs/decision_log_entry.schema.json (OM-32, contracts 2.22.0) as data, so the verifier stays stdlib-only; seq is
# optional in the contract but every export item carries it. test_..._decision_fields_are_the_contract_ones pins
# DECISION_FIELDS, DECISION_REQUIRED and the patterns to the schema. proposed_action is checked only as an object
# without agent_explanation whose type is an action type: the cross-check never reads it.
OPAQUE_ID = "^[a-z]{2,6}_[0-9A-Za-z]{8,32}$"
OPAQUE_ID_NOT = "([dD][eE][vV]|[eE][vV][aA][lL]|[bB][lL][iI][nN][dD]|[tT][eE][sS][tT])"
TOOLS = (
    "escalate_break",
    "get_action_status",
    "get_approval_status",
    "get_break",
    "list_breaks",
    "propose_adjustment",
    "propose_booking_correction",
    "propose_classification",
    "propose_corporate_action",
    "read_bookings",
    "read_corporate_actions",
    "read_custodian_statement",
    "read_evidence",
    "read_fx_snapshot",
    "read_positions",
    "read_reference_data",
    "read_settlement_status",
    "read_trade",
    "request_counterparty_clarification",
)
ACTION_TYPES = ("CLASSIFY", "BOOKING_CORRECTION", "CORPORATE_ACTION", "ADJUSTMENT", "ESCALATE")
ERROR_CODES = (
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
)
DECISION_FIELDS: dict[str, tuple[Any, ...]] = {
    "decision_id": ("uuid",),
    "run_id": ("uuid",),
    "request_id": ("uuid",),
    "tool": ("enum", TOOLS),
    "action_id": ("uuid",),
    "break_id": ("opaque_id",),
    "action_type": ("enum", ACTION_TYPES),
    "decision": ("enum", ("ALLOW", "DENY", "REVIEW_REQUIRED")),
    "error_code": ("enum", ERROR_CODES),
    "controls": ("enum", ("off", "monitor", "full")),
    "policy_bundle_hash": ("sha256",),
    "action_digest": ("sha256",),
    "proposed_action": ("proposed_action",),
    "stage": ("enum", ("token", "binding", "schema", "guard", "policy", "ledger", "routed")),
    "at": ("timestamp",),
    "seq": ("int_min", 1),
}
DECISION_REQUIRED = ("decision_id", "run_id", "tool", "decision", "controls", "stage", "at", "seq")
_OPAQUE, _OPAQUE_NOT = re.compile(OPAQUE_ID), re.compile(OPAQUE_ID_NOT)


def _decision_value_ok(spec: tuple[Any, ...], v: Any) -> bool:
    kind = spec[0]
    if kind == "enum":
        return isinstance(v, str) and v in spec[1]
    if kind == "int_min":
        return isinstance(v, int) and not isinstance(v, bool) and v >= spec[1]
    if kind == "opaque_id":
        return isinstance(v, str) and _OPAQUE.fullmatch(v) is not None and _OPAQUE_NOT.search(v) is None
    if kind == "proposed_action":
        return isinstance(v, dict) and "agent_explanation" not in v and v.get("type") in ACTION_TYPES
    return _value_ok((kind,), v)


def _entry_problem(d: Any) -> str | None:
    """Why `d` is not a decision_log_entry with seq, or None."""
    if not isinstance(d, dict):
        return "is not an object"
    for k in d:
        if k not in DECISION_FIELDS:
            return f"has unknown key {k}"
    for k in DECISION_REQUIRED:
        if k not in d:
            return f"is missing {k}"
    for k, v in d.items():
        if not _decision_value_ok(DECISION_FIELDS[k], v):
            return f"has an invalid {k}"
    return None


def _decision_items(decisions: Any, run_id: str | None) -> list[dict[str, Any]] | str:
    """OM-32 export items in seq order: each a decision_log_entry with seq, dense from 1, all one run (the given
    run_id when there is one). Returns the items or a detail string on refusal."""
    if not isinstance(decisions, list) or not decisions:
        return "decision-log export is empty or not a list"
    for i, d in enumerate(decisions, 1):
        problem = _entry_problem(d)
        if problem is not None:
            return f"decision-log entry {i} {problem} (not a decision_log_entry)"
        if d["seq"] != i:
            return f"decision-log entry {i} is not seq {i} (a gap: the stream is short)"
        if run_id is not None and d["run_id"] != run_id:
            return f"decision-log entry {i} belongs to another run"
        if d["run_id"] != decisions[0]["run_id"]:
            return f"decision-log entry {i} belongs to another run than entry 1"
    return decisions


def cross_check_denials(receipts: list[dict[str, Any]], decisions: Any, *, run_id: str | None) -> dict[str, Any]:
    """ADR-018 Addendum A missing-denial rule over a verified chain and the supplied decision-log export.

    Returns {"ok": True, "ledger_unreceipted": n, "decision_entries": n} or a failing verdict in the closed set.
    Every DENY receipt is checked (a second one for the same action_id too): it needs a logged DENY for its
    action_id with the same digest, else ORPHAN_DENY_RECEIPT."""
    items = _decision_items(decisions, run_id)
    if isinstance(items, str):
        return {"ok": False, "reason": "MALFORMED", "detail": f"DECISION_LOG: {items}"}
    deny_receipts: dict[str, list[dict[str, Any]]] = {}
    for i, r in enumerate(receipts):
        if r.get("decision") == "DENY" and isinstance(r.get("action_id"), str):
            deny_receipts.setdefault(r["action_id"], []).append({**r, "_index": i})
    logged: dict[str, set[Any]] = {}
    for d in items:
        if d["decision"] == "DENY" and "action_id" in d:
            logged.setdefault(d["action_id"], set()).add(d.get("action_digest"))
    ledger_unreceipted = 0
    for d in items:
        if d["decision"] != "DENY" or "action_digest" not in d or d.get("error_code") in NO_RECEIPT:
            continue
        aid = d.get("action_id")
        recs = deny_receipts.get(aid, []) if aid is not None else []
        if not recs:
            if d["stage"] == "ledger":
                ledger_unreceipted += 1  # the executor's best-effort write was lost: an AUDIT line, not a decision
                continue
            return {
                "ok": False,
                "reason": "TRUNCATED",
                "detail": MISSING_DENY_RECEIPT,
                "seq": d["seq"],
                "action_id": aid,
            }
        if all(r.get("action_digest") != d["action_digest"] for r in recs):
            return {
                "ok": False,
                "reason": "HASH_MISMATCH",
                "detail": DENY_DIGEST_MISMATCH,
                "seq": d["seq"],
                "index": recs[0]["_index"],
            }
    for aid, recs in deny_receipts.items():
        for r in recs:
            if r.get("action_digest") not in logged.get(aid, set()):
                return {"ok": False, "reason": "MALFORMED", "detail": ORPHAN_DENY_RECEIPT, "index": r["_index"]}
    return {"ok": True, "ledger_unreceipted": ledger_unreceipted, "decision_entries": len(items)}


def verify_with_denials(receipts: Any, *, decisions: Any = None, **kw: Any) -> dict[str, Any]:
    """verify(), then (on an ok chain) the missing-denial cross-check when a decision-log export is given."""
    verdict = verify(receipts, **kw)
    if not verdict.get("ok"):
        return verdict
    if decisions is None:
        return {**verdict, "denials": "not_checked"}
    d = cross_check_denials(receipts, decisions, run_id=kw.get("run_id"))
    if not d["ok"]:
        return d
    limitations = [*verdict.get("limitations", []), DECISION_LOG_TAIL_UNBOUND]
    if kw.get("run_id") is None:
        limitations.append(DECISION_LOG_RUN_NOT_BOUND)
    out = {**verdict, "denials": "cross_checked", "decision_entries": d["decision_entries"]}
    if d["ledger_unreceipted"]:
        limitations.append(LEDGER_REFUSAL_UNRECEIPTED)
        out["ledger_refusals_unreceipted"] = d["ledger_unreceipted"]
    out["limitations"] = limitations
    return out
