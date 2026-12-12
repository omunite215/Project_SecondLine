"""`python -m sl_eval.prereg freeze --date YYYY-MM-DD [--dry-run] [--amendment AMENDMENT-N]` · `verify` · `prompt-hash`.

Exit codes: 0 ok / would freeze; 1 refused; 3 dry run found inputs that aren't final; 2 usage.
"""

from __future__ import annotations

import argparse
import json
import sys

from sl_eval.prereg.core import FROZEN, FreezeRefused, agent_session, collect, expected_prompt_hash, freeze, verify_live


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sl_eval.prereg", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze", help="freeze the preregistration (Kunal, own terminal) or --dry-run")
    f.add_argument("--date", help="YYYY-MM-DD (required unless --dry-run)")
    f.add_argument(
        "--dry-run", action="store_true", help="report what would be pinned and every blocker; writes nothing"
    )
    f.add_argument("--amendment", help="AMENDMENT-N when re-freezing after a registered amendment (F8)")
    v = sub.add_parser("verify", help="compare the working tree with the latest freeze (F6)")
    v.add_argument("--date", help="a specific frozen dir instead of LATEST")
    sub.add_parser("prompt-hash", help="print the frozen prompt bundle hash (F6b)")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "freeze" and a.dry_run:
            inputs, problems = collect()
            if agent_session():
                print("dry run in an AI-agent session: sealed eval/blind MANIFESTs are not read (F7)")
            print(json.dumps(inputs, indent=1, sort_keys=True, ensure_ascii=False))
            if problems:
                print(f"\nWOULD REFUSE: {len(problems)} input(s) not final")
                for p in problems:
                    print(f"  - {p}")
                return 3
            print("\nwould freeze: every input is final")
            return 0
        if a.cmd == "freeze":
            if not a.date:
                ap.error("freeze needs --date (or --dry-run)")
            target = freeze(on=a.date, amendment=a.amendment)
            print(f"frozen: {target}; LATEST → {a.date}. Commit {FROZEN}/ in a PR both owners approve (F9).")
            return 0
        if a.cmd == "verify":
            drift = verify_live(on=a.date)
            if drift:
                print("prereg verify: the working tree differs from the freeze:")
                for d in drift:
                    print(f"  - {d}")
                return 1
            print("prereg verify: every pinned input matches the freeze")
            return 0
        print(expected_prompt_hash())
        return 0
    except FreezeRefused as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
