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

from sl_audit.chain import CLAIM, verify_chain
from sl_audit.jcs import JcsError, parse


def _load(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [parse(line) for line in text.splitlines() if line.strip()]
    return parse(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sl-verify", description="Verify a Second-Line receipt chain (SH-08, ADR-018).")
    ap.add_argument("receipts", type=Path, help="JSON array of receipts, or JSONL with one receipt per line")
    args = ap.parse_args(argv)
    try:
        receipts = _load(args.receipts)
    except OSError as e:
        print(f"sl-verify: cannot read {args.receipts}: {e.strerror}", file=sys.stderr)
        return 2
    except (JcsError, UnicodeDecodeError) as e:
        out = {"ok": False, "reason": "MALFORMED", "index": 0, "detail": f"unparseable input: {e}", "claim": CLAIM}
        print(json.dumps(out, indent=1))
        return 1
    verdict = verify_chain(receipts)
    count = len(receipts) if isinstance(receipts, list) else 0
    print(json.dumps({**verdict, "receipts": count, "claim": CLAIM}, indent=1))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
