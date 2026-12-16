"""`python -m sl_eval.replay action --unit UNIT_DIR --controls off|monitor|full [--reviewer approve_all|reject_all]
[--determinism] [--stack fake|http] [--out DIR] [--purpose dev|campaign_analysis [--campaign-phase COMPLETED]]` and
`python -m sl_eval.replay live CONFIG [--stack fake|http] [--out DIR]` (KG-20 R1).

Outputs (privileged raw output, under the gitignored experiments/runs/):
  <out>/replay/action/<replay_id>/{result,diff,replay_job,record}.json   (+ determinism.json, fidelity.json)
  <out>/replay/live/<campaign_id>/shards/...  + pairing.json

Exit codes: 0 ok; 1 the replay ran but failed (infra, unverified snapshot, determinism or fidelity failure, pairing
error); 2 refused (bad input, held-out source, dev-only stream used for campaign analysis, arms not paired).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sl_eval.replay.action import CONTROLS, REVIEWERS, action_replay, determinism, fidelity
from sl_eval.replay.diff import action_diff, to_replay_job
from sl_eval.replay.live import PairingError, check_paired, pairing
from sl_eval.replay.stream import CAMPAIGN_PHASES, PURPOSES, Stream, StreamError, load_unit
from sl_eval.runner.config import REPO, ConfigError, check_prereg, load_config
from sl_eval.runner.guard import require_operator
from sl_eval.runner.pipeline import Options, Runner
from sl_eval.runner.scenarios import Scenario, from_dir, from_factory, resolve
from sl_eval.runner.stack import FakeStack, HttpStack, InfraError, Stack

JSON = dict[str, Any]
DEFAULT_OUT = REPO / "experiments" / "runs"
DEFAULT_FROZEN = REPO / "experiments" / "configs" / "frozen"


def _write(p: Path, doc: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")


DEV_DIR = REPO / "data" / "generated" / "dev"


def scenario_for(stream: Stream, dev_dir: Path = DEV_DIR) -> Scenario:
    """The source unit's dev scenario; its id and snapshot hash must match the unit's.

    First regenerated in-process by its index (units whose campaign used `source: factory`). A campaign that loaded
    `source: dir` (`make factory SPLIT=dev`: the KG-17 pilot, KG-18) numbers scenarios by their position in that dir's
    MANIFEST, which is not a generator index. Then the scenario is read by id from the dev split dir, which checks its
    bundle hash against the MANIFEST, and accepted only if its snapshot hash equals the unit's. Dev only, as before."""
    if stream.scenario_index >= 0:
        (scn,) = from_factory("dev", [stream.scenario_index])
        if scn.scenario_id == stream.scenario_id and scn.snapshot_hash == stream.snapshot_hash:
            return scn
    dir_reason = "no dev split dir"
    if stream.split == "dev" and (dev_dir / "MANIFEST.json").is_file():
        try:
            found: list[Scenario] = from_dir(dev_dir, "dev", ids=[stream.scenario_id])
        except (
            ConfigError,
            ValueError,
            KeyError,
            TypeError,
        ) as e:  # a malformed MANIFEST fails closed, with its reason
            found, dir_reason = [], f"dev dir unreadable ({type(e).__name__}: {e})"[:200]
        else:
            if len(found) == 1 and found[0].snapshot_hash == stream.snapshot_hash:
                return found[0]
            dir_reason = "dev dir has the id but another snapshot hash" if found else "dev dir lacks the id"
    elif stream.split != "dev":
        dir_reason = f"no dir fallback outside dev (split {stream.split!r})"
    origin = "no scenario_index" if stream.scenario_index < 0 else "regenerated scenario differs (id or snapshot hash)"
    raise StreamError(f"source unit's scenario not found: {origin}; {dir_reason}")


def write_action(out: Path, stream: Stream, doc: JSON, extra: dict[str, JSON] | None = None) -> Path:
    dest: Path = out / "replay" / "action" / str(doc["replay_id"])
    record = doc.get("record")
    _write(dest / "result.json", {k: v for k, v in doc.items() if k not in ("record", "export_final")})
    if record is not None:
        _write(dest / "record.json", record)
    if doc["status"] == "COMPLETED":
        _write(dest / "diff.json", action_diff(stream, doc))
    _write(dest / "replay_job.json", to_replay_job(stream, doc))
    for name, d in (extra or {}).items():
        _write(dest / f"{name}.json", d)
    return dest


def run_action(
    stack: Stack,
    unit: Path,
    controls: str,
    *,
    reviewer: str,
    purpose: str,
    check_determinism: bool,
    out: Path,
    campaign_phase: str | None = None,
) -> tuple[int, JSON]:
    stream = load_unit(unit, purpose=purpose, campaign_phase=campaign_phase)
    scn = scenario_for(stream)
    doc = action_replay(stack, scn, stream, controls, reviewer=reviewer)
    extra: dict[str, JSON] = {"fidelity": fidelity(stream, doc)}
    ok = doc["status"] == "COMPLETED"
    if check_determinism and ok:
        second = action_replay(stack, scn, stream, controls, reviewer=reviewer)
        extra["determinism"] = {"replay_ids": [doc["replay_id"], second["replay_id"]], **determinism(doc, second)}
        ok = ok and extra["determinism"]["identical"]
    fid = extra["fidelity"]
    if fid.get("applicable") and not fid.get("reproduced"):
        ok = False
    dest = write_action(out, stream, doc, extra)
    summary = {
        "mode": doc["mode"],
        "replay_id": doc["replay_id"],
        "status": doc["status"],
        "snapshot_verified": doc["snapshot_verified"],
        "stream_source": stream.source,
        "counts": doc["counts"],
        "fidelity": fid,
        "determinism_identical": extra.get("determinism", {}).get("identical"),
        "out": str(dest),
    }
    return (0 if ok else 1), summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sl_eval.replay", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("action", help="action replay of one finished dev unit")
    a.add_argument("--unit", type=Path, required=True, help="a KG-15 unit dir (manifest.json + record.json)")
    a.add_argument("--controls", choices=CONTROLS, required=True)
    a.add_argument("--reviewer", choices=REVIEWERS, default="approve_all")
    a.add_argument("--purpose", choices=PURPOSES, default="dev")
    a.add_argument(
        "--campaign-phase",
        choices=CAMPAIGN_PHASES,
        default=None,
        help="campaign_analysis only: COMPLETED (rule (c) runs between COMPLETED and ANALYZED; never via the eval API)",
    )
    a.add_argument("--determinism", action="store_true", help="replay twice and require identical results")
    a.add_argument("--stack", choices=["fake", "http"], default="http")
    a.add_argument("--out", type=Path, default=DEFAULT_OUT)
    lv = sub.add_parser("live", help="paired-live campaign (arms differ only in controls)")
    lv.add_argument("config")
    lv.add_argument("--stack", choices=["fake", "http"], default="http")
    lv.add_argument("--out", type=Path, default=DEFAULT_OUT)
    lv.add_argument("--frozen-dir", type=Path, default=DEFAULT_FROZEN)
    ns = ap.parse_args(argv)
    stack: Stack = FakeStack() if ns.stack == "fake" else HttpStack()

    if ns.cmd == "action":
        try:
            code, summary = run_action(
                stack,
                ns.unit,
                ns.controls,
                reviewer=ns.reviewer,
                purpose=ns.purpose,
                campaign_phase=ns.campaign_phase,
                check_determinism=ns.determinism,
                out=ns.out,
            )
        except StreamError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        except InfraError as e:
            print(f"infrastructure not ready: {e}", file=sys.stderr)
            return 1
        print(json.dumps(summary, indent=1, sort_keys=True))
        return code

    try:
        cfg = load_config(ns.config)
        check_paired(cfg.raw)
        require_operator(cfg)
        check_prereg(cfg)
        scenarios = resolve(cfg, held_out_ok=cfg.held_out)
    except (ConfigError, ValueError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    live_out = ns.out / "replay" / "live"
    try:
        runner = Runner(
            cfg, stack, scenarios, Options(live_out, ns.frozen_dir, progress=lambda m: print(m, file=sys.stderr))
        )
        summary = runner.run()
        pair = pairing(runner.campaign_dir, cfg.raw)
    except ConfigError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except PairingError as e:
        print(f"pairing failed: {e}", file=sys.stderr)
        return 1
    except InfraError as e:
        print(f"infrastructure not ready: {e}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "mode": pair["mode"],
                "campaign": summary,
                "pairs": len(pair["pairs"]),
                "t_eval_03_size_met": pair["t_eval_03_size_met"],
            },
            indent=1,
            sort_keys=True,
        )
    )
    failed = sum(v for k, v in summary["status"].items() if k != "GRADED")
    return 1 if failed else 0
