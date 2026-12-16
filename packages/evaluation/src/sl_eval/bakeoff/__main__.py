"""`python -m sl_eval.bakeoff select|render|results` (KG-10 bake-off). Exit: 0 written; 2 refused (nothing written)."""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path

from sl_eval.bakeoff import configs, results, select
from sl_eval.runner.config import REPO

RUNS = REPO / "experiments" / "runs"
PILOT_LIST = REPO / "experiments" / "campaigns" / "pilot" / "pilot-dev.scenarios.txt"
FRONTIER_RUNS, OPEN_WEIGHT_RUNS = 300, 3000  # PROTOCOL rule 2 projections


def _rel(p: Path) -> str:
    return str(p.relative_to(REPO)) if p.is_relative_to(REPO) else str(p)


def cmd_select(a: argparse.Namespace) -> int:
    from sl_agent import prompts

    from sl_eval.pilot import draw

    if configs.SCENARIOS_TXT.exists() and not a.force:
        print(
            f"refused: {_rel(configs.SCENARIOS_TXT)} exists; the list is fixed before the first run (FORCE=1 only "
            "before any bake-off run, and say why in the PR)"
        )
        return 2
    excl: dict[str, str] = {}
    ids = list(prompts.excluded_scenarios())
    excl["kg09-fewshots"] = f"{len(ids)} id(s)"
    if PILOT_LIST.exists():
        p = draw.read_id_list(PILOT_LIST)
        ids += p
        excl["kg17-pilot"] = f"{len(p)} id(s)"
    try:
        picks = select.select(draw.dev_candidates(), exclude=ids)  # KG-17 P2 (c): the later pilot may overlap this list
    except select.SelectError as e:
        print(f"refused: {e}")
        return 2
    configs.SCENARIOS_TXT.write_text(select.render_list(picks, excl), encoding="utf-8")
    print(f"wrote {_rel(configs.SCENARIOS_TXT)} ({len(picks)} scenarios)")
    return 0


def cmd_render(a: argparse.Namespace) -> int:
    from sl_eval.pilot import draw

    if not configs.SCENARIOS_TXT.exists():
        print("refused: scenarios.txt is missing; run `make bakeoff-select` first")
        return 2
    ids = draw.read_id_list(configs.SCENARIOS_TXT)
    try:
        paths = [configs.write(p, ids) for p in a.profiles]
    except (configs.RenderError, ValueError) as e:
        print(f"refused: {e}")
        return 2
    for p in paths:
        print(f"wrote {_rel(p)}  →  make campaign CFG={_rel(p)}")
    return 0


def cmd_results(a: argparse.Namespace) -> int:
    from sl_agent.llm.profiles import get_profile

    table, runs = {}, {}
    local: set[str] = set()
    for p in a.profiles:
        camp = RUNS / f"cmp_bakeoff-{p}"
        try:
            table[p] = results.measure(camp)
        except ValueError as e:
            print(f"refused: {p}: {e}")
            return 2
        prof = get_profile(p)
        runs[p] = FRONTIER_RUNS if prof.backend == "anthropic" else OPEN_WEIGHT_RUNS
        if prof.price() is None:
            local.add(p)  # PROTOCOL rule 2 AMENDED 2026-12-15: unpriced local candidates project Mac-hours
    try:
        pick, why = results.choose(
            table,
            runs,
            Decimal(a.budget_usd) if a.budget_usd else None,
            local=frozenset(local),
            calendar_hours=Decimal(a.calendar_hours) if a.calendar_hours else None,
        )
    except ValueError as e:
        print(f"refused: {e}")
        return 2
    out = configs.EVIDENCE / "results.md"
    out.write_text(results.render_md(table, pick, why, a.tools, frozenset(local)), encoding="utf-8")
    print(f"wrote {_rel(out)}; pick: {pick or 'none eligible'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sl_eval.bakeoff", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select", help="write scenarios.txt by the protocol's fixed rule (dev only)")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_select)
    r = sub.add_parser("render", help="one campaign config per candidate profile")
    r.add_argument("profiles", nargs="+")
    r.set_defaults(fn=cmd_render)
    t = sub.add_parser("results", help="results.md: the measures + the selection rule")
    t.add_argument("profiles", nargs="+")
    t.add_argument("--tools", required=True, choices=("SIMULATED", "LIVE"), help="tools label for every row")
    t.add_argument("--budget-usd", default="", help="campaign budget for rule 2 (optional)")
    t.add_argument(
        "--calendar-hours",
        default="",
        help="Mac-hours available for the campaign; required when any candidate is local",
    )
    t.set_defaults(fn=cmd_results)
    a = ap.parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    sys.exit(main())
