"""`python -m sl_eval.runner run CONFIG [--shard i/n] [--concurrency k] [--stack fake|http] [--dry-run]`,
`... merge CAMPAIGN_DIR`, `... check CAMPAIGN_DIR` (KG-15 E1).

Exit codes: 0 ok; 1 a check/merge found problems or a unit failed; 2 refused (bad config, frozen-config change,
held-out guard). `check` and `merge` print counts only, so they are safe during a held-out campaign.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sl_eval.runner import results
from sl_eval.runner.config import REPO, ConfigError, check_prereg, load_config
from sl_eval.runner.guard import require_operator
from sl_eval.runner.pipeline import Options, Runner
from sl_eval.runner.scenarios import resolve
from sl_eval.runner.stack import FakeStack, HttpStack, InfraError
from sl_eval.runner.units import Shard

DEFAULT_OUT = REPO / "experiments" / "runs"
DEFAULT_FROZEN = REPO / "experiments" / "configs" / "frozen"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sl_eval.runner", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run (or resume) a campaign shard")
    r.add_argument("config")
    r.add_argument("--shard", default="1/1")
    r.add_argument("--concurrency", type=int, default=None)
    r.add_argument("--stack", choices=["fake", "http"], default="http")
    r.add_argument("--out", type=Path, default=DEFAULT_OUT)
    r.add_argument("--frozen-dir", type=Path, default=DEFAULT_FROZEN)
    r.add_argument("--dry-run", action="store_true", help="validate and print the plan (counts only); run nothing")
    for name in ("check", "merge"):
        c = sub.add_parser(name)
        c.add_argument("campaign_dir", type=Path)
    a = ap.parse_args(argv)

    if a.cmd in ("check", "merge"):
        rep = results.check(a.campaign_dir) if a.cmd == "check" else results.merge(a.campaign_dir)
        print(json.dumps(rep, indent=1, sort_keys=True))
        return 0 if rep["ok"] else 1

    try:
        cfg = load_config(a.config)
        shard = Shard.parse(a.shard)
        require_operator(cfg)  # eval/blind: operator only, in their own terminal (never an AI agent)
        check_prereg(cfg)
        scenarios = resolve(cfg, held_out_ok=cfg.held_out)  # only reached past the guard
    except (ConfigError, ValueError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if a.dry_run:
        units = shard.select([u for u in Runner(cfg, FakeStack(), scenarios, Options(a.out, a.frozen_dir)).units])
        print(
            json.dumps(
                {
                    "campaign_id": cfg.campaign_id,
                    "config_hash": cfg.config_hash,
                    "shard": shard.label,
                    "scenarios": len(scenarios),
                    "units_in_shard": len(units),
                },
                indent=1,
            )
        )
        return 0
    try:
        stack = FakeStack() if a.stack == "fake" else HttpStack()
        runner = Runner(cfg, stack, scenarios, Options(a.out, a.frozen_dir, shard, a.concurrency))
        summary = runner.run()
    except ConfigError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except InfraError as e:
        if e.cls == "config":  # MISSING_ENV / BAD_URL: refused, like any config error (review #124)
            print(f"refused: {e.code}: {e}", file=sys.stderr)
            return 2
        print(f"infrastructure not ready: {e}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=1, sort_keys=True))
    failed = sum(v for k, v in summary["status"].items() if k != "GRADED")
    return 1 if failed else 0
