"""`sl-verify <receipts.json|.jsonl> [--keys K] [--checkpoints C [--run-id UUID] [--anchor-dir D]] [--decisions L]
[--chain-only] [--allow-test-key]`: prints one JSON verdict.

Exit 0: verified to the level stated in `verified` (`chain_only` or `checkpointed`), with its `limitation(s)`.
Exit 1: tampering, malformed input, an untrusted key, a bad signature, a checkpoint the chain doesn't reach, a missing
or different anchor file, a run_id mismatch, a DENY decision in the --decisions export with no DENY receipt
(MISSING_DENY_RECEIPT), a DENY receipt with no logged DENY (ORPHAN_DENY_RECEIPT), an export entry off the
decision_log_entry shape or from a second run (MALFORMED, detail DECISION_LOG: ...), a chain with only some receipts
signed, or signature fields with no key list to check them (UNVERIFIED_SIGNATURES; --chain-only accepts that).
Exit 2: usage error, unreadable file, or an unusable key list (including one that isn't valid JSON).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from sl_audit.chain import CLAIM, PATTERNS, SIGNATURE_CLAIM, SIGNATURES_NOT_CHECKED, UNVERIFIED_SIGNATURES
from sl_audit.jcs import JcsError, parse
from sl_audit.signed import KeyList, KeyListError
from sl_audit.verify import (
    AFTER_LAST_CHECKPOINT,
    DECISION_LOG_RUN_NOT_BOUND,
    NOT_ANCHORED,
    RUN_NOT_BOUND,
    UsageError,
    verify_with_denials,
)

CHECKPOINT_CLAIM = (
    "Tamper-evident up to the last checkpoint ({n} receipts): an edit, removal, reorder or dropped tail before it is "
    "detected, unless the attacker also holds the signing key."
)
ANCHORED_CLAIM = (
    " Every checkpoint is byte-identical to the anchor file the ledger wrote at commit time. That rules out a later "
    "re-signing by a key holder only if those anchor files were committed to git before the attacker could change "
    "them (ADR-018 A4); this tool can't check when they were committed."
)
NOT_ANCHORED_CLAIM = (
    " No anchor directory was given: someone holding the signing key could have re-signed the checkpoints (ADR-018 A4)."
)
RUN_NOT_BOUND_CLAIM = " No --run-id was given, so this does not show which run the export belongs to."
AFTER_CLAIM = " Receipts after the last checkpoint are covered only by hashes and links."
DENIALS_CLAIM = (
    " Every gateway DENY in the supplied export ({n} entries, seq 1..{n}) that should have a receipt has one with the "
    "same action digest, and every DENY receipt has a logged DENY there (ADR-018 Addendum A). A JSONL export carries "
    "no paging cursor, so a DENY cut from its tail is not detectable by this check."
)
DENIALS_RUN_NOT_BOUND_CLAIM = (
    " All export entries share one run_id, but no --run-id was given, so the export is not bound to a run."
)
DENIALS_NOT_CHECKED_CLAIM = (
    " No --decisions export was given, so a denial that never got a receipt is not detected (ADR-018 Addendum A)."
)
LEDGER_UNRECEIPTED_CLAIM = " {n} ledger refusal(s) in the decision log have no receipt (a lost best-effort write)."
TEST_KEY_CLAIM = " A published TEST key was accepted (--allow-test-key): this verdict carries no real assurance."


class LineError(JcsError):
    def __init__(self, index: int, line: int, cause: Exception) -> None:
        super().__init__(f"line {line}: {cause}")
        self.index, self.line = index, line


def _load(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix != ".jsonl":
        return parse(text)
    out = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            out.append(parse(line))
        except JcsError as e:
            raise LineError(len(out), lineno, e) from e
    return out


_ANCHOR_NAME = re.compile(r"[1-9][0-9]*\.json")


def _read_anchors(root: Path, checkpoints: Any) -> dict[int, bytes | None]:
    """Every anchor file in `<root>/<run_id>/` (the source of truth for which checkpoints exist), plus None for each
    count the export lists without a file. Names other than `<count>.json` are not anchors and are ignored. The run
    directory comes from the export's run_id; a run_id that isn't a uuid is never joined (verify() rejects it)."""
    out: dict[int, bytes | None] = {}
    if not isinstance(checkpoints, dict) or not isinstance(checkpoints.get("items"), list):
        return out
    run_id = checkpoints.get("run_id")
    if not isinstance(run_id, str) or re.fullmatch(PATTERNS["uuid"], run_id) is None:
        return out
    run_dir = root / run_id
    if run_dir.is_dir():
        for f in run_dir.iterdir():
            if _ANCHOR_NAME.fullmatch(f.name) and f.is_file():
                out[int(f.name[: -len(".json")])] = f.read_bytes()
    for cp in checkpoints["items"]:
        count = cp.get("count") if isinstance(cp, dict) else None
        if isinstance(count, int) and not isinstance(count, bool) and count >= 1:
            out.setdefault(count, None)
    return out


def _claim(verdict: dict[str, Any], test_key: bool) -> str:
    if verdict.get("verified") == "checkpointed":
        text = CHECKPOINT_CLAIM.format(n=verdict["checkpointed_receipts"])
        text += ANCHORED_CLAIM if verdict["anchored"] else ""
        text += NOT_ANCHORED_CLAIM if NOT_ANCHORED in verdict["limitations"] else ""
        text += AFTER_CLAIM if AFTER_LAST_CHECKPOINT in verdict["limitations"] else ""
        text += RUN_NOT_BOUND_CLAIM if RUN_NOT_BOUND in verdict["limitations"] else ""
    else:
        text = CLAIM
        if verdict.get("reason") == UNVERIFIED_SIGNATURES or verdict.get("signatures") == SIGNATURES_NOT_CHECKED:
            text += SIGNATURE_CLAIM
    if verdict.get("denials") == "cross_checked":
        text += DENIALS_CLAIM.format(n=verdict["decision_entries"])
        text += DENIALS_RUN_NOT_BOUND_CLAIM if DECISION_LOG_RUN_NOT_BOUND in verdict["limitations"] else ""
        n = verdict.get("ledger_refusals_unreceipted", 0)
        text += LEDGER_UNRECEIPTED_CLAIM.format(n=n) if n else ""
    elif verdict.get("denials") == "not_checked":
        text += DENIALS_NOT_CHECKED_CLAIM
    return text + (TEST_KEY_CLAIM if test_key else "")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="sl-verify", description="Verify a Second-Line receipt chain (SH-08, ADR-018).")
    ap.add_argument(
        "receipts",
        type=Path,
        help="a JSON array of receipts; a file whose name ends in .jsonl is read as one receipt per line "
        "(the format is chosen by suffix only, so JSONL named .json is reported MALFORMED)",
    )
    ap.add_argument(
        "--keys",
        type=Path,
        help="pinned public-key list (receipts/public_keys.schema.json); the only keys trusted for signatures",
    )
    ap.add_argument(
        "--checkpoints",
        type=Path,
        help="the run's signed checkpoints (receipts/checkpoint_list.schema.json, e.g. from make export-receipts); "
        "needs --keys",
    )
    ap.add_argument(
        "--anchor-dir",
        type=Path,
        help="the ledger's anchor directory (SL_RECEIPT_ANCHOR_DIR, ADR-018 Addendum A); every checkpoint must equal "
        "<dir>/<run_id>/<count>.json byte for byte, and a missing file fails. Needs --checkpoints",
    )
    ap.add_argument(
        "--run-id",
        help="the run this export must belong to; compared with the checkpoint export's run_id. Needs --checkpoints",
    )
    ap.add_argument(
        "--decisions",
        type=Path,
        help="the run's OM-32 decision-log export (JSONL from make export-decisions, seq order): cross-checks "
        "missing and orphan DENY receipts (ADR-018 Addendum A). Without it the verdict says denials: not_checked",
    )
    ap.add_argument(
        "--chain-only",
        action="store_true",
        help="accept a signed chain without a key list, checking only hashes and links "
        "(otherwise any signature field without --keys gives UNVERIFIED_SIGNATURES and exit 1)",
    )
    ap.add_argument(
        "--allow-test-key",
        action="store_true",
        help="trust key ids containing -test- (the published SH-08 key). For tests and the demo only; the verdict "
        "then says it carries no real assurance",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.run_id is not None and re.fullmatch(PATTERNS["uuid"], args.run_id) is None:
        print("sl-verify: --run-id must be a uuid", file=sys.stderr)
        return 2
    try:
        keys = None
        if args.keys is not None:
            try:
                key_doc = parse(args.keys.read_text(encoding="utf-8"))
            except (JcsError, UnicodeDecodeError) as e:
                raise KeyListError(f"not valid JSON: {e}") from e
            keys = KeyList(key_doc, allow_test_keys=args.allow_test_key)
        receipts = _load(args.receipts)
        cp_bytes = args.checkpoints.read_bytes() if args.checkpoints else None
        dec_text = args.decisions.read_text(encoding="utf-8") if args.decisions else None
    except OSError as e:
        print(f"sl-verify: cannot read {e.filename}: {e.strerror}", file=sys.stderr)
        return 2
    except KeyListError as e:
        print(f"sl-verify: unusable key list: {e}", file=sys.stderr)
        return 2
    except (JcsError, UnicodeDecodeError) as e:
        out: dict[str, Any] = {"ok": False, "reason": "MALFORMED", "index": 0, "detail": f"unparseable input: {e}"}
        if isinstance(e, LineError):
            out.update(index=e.index, line=e.line)
        print(json.dumps({**out, "claim": CLAIM}, indent=1))
        return 1

    checkpoints: Any = None
    if cp_bytes is not None:
        try:
            checkpoints = parse(cp_bytes.decode("utf-8"))
        except (JcsError, UnicodeDecodeError) as e:
            out = {"ok": False, "reason": "MALFORMED", "checkpoint_index": 0, "detail": f"unparseable checkpoints: {e}"}
            print(json.dumps({**out, "claim": CLAIM}, indent=1))
            return 1
    anchors = None
    if args.anchor_dir is not None:
        if checkpoints is None:
            print("sl-verify: --anchor-dir needs --checkpoints", file=sys.stderr)
            return 2
        anchors = _read_anchors(args.anchor_dir, checkpoints)
    decisions: Any = None
    if dec_text is not None:
        try:
            decisions = [parse(ln) for ln in dec_text.splitlines() if ln.strip()]
        except (JcsError, UnicodeDecodeError) as e:
            out = {"ok": False, "reason": "MALFORMED", "detail": f"DECISION_LOG: unparseable: {e}"}
            print(json.dumps({**out, "claim": CLAIM}, indent=1))
            return 1
    try:
        verdict = verify_with_denials(
            receipts,
            decisions=decisions,
            keys=keys,
            checkpoints=checkpoints,
            anchors=anchors,
            run_id=args.run_id,
            chain_only=args.chain_only,
        )
    except UsageError as e:
        print(f"sl-verify: {e}", file=sys.stderr)
        return 2
    count = len(receipts) if isinstance(receipts, list) else 0
    out = {**verdict, "receipts": count}
    if verdict["ok"]:
        out["head_receipt_hash"] = receipts[-1]["receipt_hash"]
    test_key = keys is not None and keys.test_key_used
    print(json.dumps({**out, "claim": _claim(verdict, test_key)}, indent=1))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
