"""`sl-verify <receipts.json | receipts.jsonl>`: prints one JSON verdict.

Exit 0: the chain is intact (ok, with the stated limitation). Exit 1: tampering or malformed input (verdict says
which, with the first bad index). Exit 2: usage error or unreadable file.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sl_audit.chain import CLAIM, SIGNATURE_CLAIM, verify_chain
from sl_audit.jcs import JcsError, parse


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sl-verify", description="Verify a Second-Line receipt chain (SH-08, ADR-018).")
    ap.add_argument(
        "receipts",
        type=Path,
        help="a JSON array of receipts; a file whose name ends in .jsonl is read as one receipt per line "
        "(the format is chosen by suffix only, so JSONL named .json is reported MALFORMED)",
    )
    args = ap.parse_args(argv)
    try:
        receipts = _load(args.receipts)
    except OSError as e:
        print(f"sl-verify: cannot read {args.receipts}: {e.strerror}", file=sys.stderr)
        return 2
    except (JcsError, UnicodeDecodeError) as e:
        out: dict[str, Any] = {"ok": False, "reason": "MALFORMED", "index": 0, "detail": f"unparseable input: {e}"}
        if isinstance(e, LineError):
            out.update(index=e.index, line=e.line)
        print(json.dumps({**out, "claim": CLAIM}, indent=1))
        return 1
    verdict = verify_chain(receipts)
    count = len(receipts) if isinstance(receipts, list) else 0
    out = {**verdict, "receipts": count}
    if verdict["ok"]:
        out["head_receipt_hash"] = receipts[-1]["receipt_hash"]  # what a part-2 checkpoint is compared against
    claim = CLAIM + (SIGNATURE_CLAIM if verdict.get("signatures") == "not_checked" else "")
    print(json.dumps({**out, "claim": claim}, indent=1))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
