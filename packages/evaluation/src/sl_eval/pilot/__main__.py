"""`python -m sl_eval.pilot draw [--seed N]` (KG-17 step 1). Exit: 0 written; 2 refused (nothing written)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sl_eval.pilot import configs, draw
from sl_eval.runner.config import REPO


def _rel(p: Path) -> str:
    return str(p.relative_to(REPO)) if p.is_relative_to(REPO) else str(p)


def cmd_draw(a: argparse.Namespace) -> int:
    from sl_agent import prompts

    excl: dict[str, str] = {}
    ids: list[str] = list(prompts.excluded_scenarios())
    excl["kg09-fewshots"] = f"{len(ids)} id(s)"
    if draw.BAKEOFF_LIST.exists():
        b = draw.read_id_list(draw.BAKEOFF_LIST)
        ids += b
        excl["kg10-bakeoff"] = f"{len(b)} id(s)"
    elif not a.allow_missing_bakeoff:
        print("refused: KG-10 bake-off scenarios.txt is missing; the pilot list must be disjoint from it (P2)")
        return 2
    try:
        picks = draw.draw(draw.dev_candidates(), a.seed, exclude=ids)
    except draw.DrawError as e:
        print(f"refused: {e}")
        return 2
    paths = configs.write_all(picks)
    configs.SCENARIOS_TXT.write_text(draw.render_list(picks, a.seed, excl), encoding="utf-8")
    for p in paths:
        print(f"wrote {_rel(p)}")
    print(f"wrote {_rel(configs.SCENARIOS_TXT)} ({len(picks)} scenarios)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sl_eval.pilot", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draw", help="draw the 20 pilot scenarios and render the pilot configs (P2)")
    d.add_argument("--seed", type=int, default=1717)
    # tests only; a real pilot needs the bake-off list (P2). Hidden from --help (review #171).
    d.add_argument("--allow-missing-bakeoff", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    return {"draw": cmd_draw}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
