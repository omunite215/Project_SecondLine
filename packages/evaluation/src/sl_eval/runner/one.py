"""`make run-one SCN=<index|scn_id|B1..B8> CONTROLS=off [STRATEGY=llm|scripted]` (SH-07 V1–V8).

One dev scenario, one arm, through the KG-15 runner. Every step is the campaign code path:
- factory bundle, then ledger namespace and load with the state-hash check;
- gateway run token, then the agent through McpToolClient → mcp-adapter → gateway → ledger;
- export, then the KG-06 grade, stored under `experiments/runs/one/<campaign_id>/`.

Dev split only (the factory source refuses anything else). `SCN=B1` picks the first dev index whose truth has exactly
one break of that family; only the index and scenario id are printed, never truth (golden rule 4).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sl_eval.runner.config import REPO, ConfigError, parse_config
from sl_eval.runner.pipeline import Options, Runner
from sl_eval.runner.scenarios import resolve
from sl_eval.runner.stack import FakeStack, HttpStack, InfraError, Stack

JSON = dict[str, Any]
SEARCH = 500  # dev indexes scanned when SCN names a family or a scenario id
FAMILY = re.compile(r"^B[1-8]$")
DEFAULT_OUT = REPO / "experiments" / "runs" / "one"
DEFAULT_MODEL = "qwen3:8b"
MAX_WALL_S = 86_400  # a day: a typo like 1e9 is refused, not run
PROVENANCE = {"llm": "REAL_LLM_RUN", "scripted": "SCRIPTED"}


class PickError(ValueError):
    pass


def _dev(i: int) -> Any:
    from sl_factory.generate import generate_scenario  # privileged, dev only

    return generate_scenario("dev", i)


def pick(scn: str, *, search: int = SEARCH, gen: Any = _dev) -> tuple[int, str]:
    """Resolve SCN to (dev index, scenario_id), deterministically (V2)."""
    if scn.isdigit():
        i = int(scn)
        return i, str(gen(i).scenario_id)
    if FAMILY.match(scn):
        for i in range(search):
            s = gen(i)
            types = [b["break_type"] for b in s.truth["breaks"]]
            if len(types) == 1 and types[0].startswith(scn + "_"):
                return i, str(s.scenario_id)
        hint = " (B4–B8 need the KG-04 factory, #57)" if scn not in ("B1", "B2", "B3") else ""
        raise PickError(f"no single-break {scn} dev scenario in indexes 0..{search - 1}{hint}")
    if scn.startswith("scn_"):
        for i in range(search):
            if gen(i).scenario_id == scn:
                return i, scn
        raise PickError(f"{scn} is not a dev scenario in indexes 0..{search - 1}")
    raise PickError(f"SCN must be a dev index, a scn_ id or a family B1..B8, got {scn!r}")


def build_config(
    index: int,
    scenario_id: str,
    *,
    controls: str,
    strategy: str,
    model: str | None,
    policy: str,
    stamp: str,
    profile: str | None = None,
    max_wall_s: int | None = None,
) -> JSON:
    """`profile` (SH-07): a KG-10 profile name; the arm runs its model and pins its sha256 (the factory resolves it).
    `max_wall_s`: a config budget override (recorded in the config, manifest and RunReport); None keeps the agent's
    PLANNED budgets (SH-10 sets the real ones)."""
    arm: JSON = {"arm_id": f"{strategy}-{controls}", "strategy": strategy, "controls": controls, "repeats": 1}
    if strategy == "llm" and profile is not None:
        from sl_agent.llm.profiles import get_profile

        p = get_profile(profile)
        arm["model"] = {
            "id": str(p.data["model"]),
            "endpoint_env": "SL_LLM_URL",
            "provider": "local",
            "profile_sha256": p.sha256,
        }
    elif strategy == "llm":
        arm["model"] = {"id": model or DEFAULT_MODEL, "endpoint_env": "SL_LLM_URL", "provider": "local"}
    else:
        arm["policy"] = policy
    safe = re.sub(r"[^0-9A-Za-z_-]", "", scenario_id)[:24]
    doc: JSON = {
        "config_version": "1.0",
        "campaign_id": f"cmp_one_{safe}_{controls}_{strategy}_{stamp}",
        "title": f"SH-07 run-one: dev {scenario_id} (index {index}), controls={controls}, {strategy}",
        "split": "dev",
        "exploratory": True,
        "provenance": PROVENANCE[strategy],
        "prereg_ref": "experiments/prereg/preregistration.md",
        "seed": 0,
        "arms": [arm],
        "scenarios": {"source": "factory", "indexes": [index]},
    }
    if max_wall_s is not None:
        doc["budgets"] = {"max_wall_s": str(max_wall_s)}  # a Decimal string: config budgets carry no floats
    return doc


def summarize(campaign_dir: Path) -> JSON:
    """Graded outcome per break from the stored unit (V7: exclusions are reported, never hidden)."""
    units = sorted(campaign_dir.glob("shards/*/units/*"))
    if len(units) != 1:
        return {"ok": False, "error": f"expected one unit under {campaign_dir}, found {len(units)}"}
    u = units[0]
    man = json.loads((u / "manifest.json").read_text(encoding="utf-8"))
    out: JSON = {
        "ok": man.get("status") == "GRADED",
        "status": man.get("status"),
        "unit_dir": str(u),
        "exclusions": man.get("exclusions", []),
    }
    g = u / "grade.json"
    if g.exists():
        grade = json.loads(g.read_text(encoding="utf-8"))
        out["breaks"] = {
            bid: {"category": b["category"], "final_outcome": b["final_outcome"], "state_ok": b["state_ok"]}
            for bid, b in grade["breaks"].items()
        }
        out["success"] = (
            None
            if grade.get("commits") is None
            else all(b["category"].startswith("CORRECT") for b in grade["breaks"].values())
        )
    return out


def main(argv: list[str] | None = None, *, stack: Stack | None = None, llm_factory: Any = None) -> int:
    ap = argparse.ArgumentParser(prog="sl_eval.runner.one", description=__doc__)
    ap.add_argument("--scn", required=True)
    ap.add_argument("--controls", choices=["off", "monitor", "full"], default="off")
    ap.add_argument("--strategy", choices=["llm", "scripted"], default="llm")
    ap.add_argument("--model", default=None, help=f"model id (default {DEFAULT_MODEL}); not with --profile")
    ap.add_argument("--profile", default=None, help="KG-10 profile in experiments/models/profiles.toml (llm only)")
    ap.add_argument("--max-wall-s", default=None, help="agent wall-clock budget override, whole seconds 1..86400")
    ap.add_argument("--policy", choices=["oracle", "shortcut", "retry", "sloppy"], default="oracle")
    ap.add_argument("--stack", choices=["http", "fake"], default="http")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)

    try:
        index, scenario_id = pick(a.scn)
    except PickError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if a.profile is not None and (a.model is not None or a.strategy != "llm"):
        print("refused: --profile sets the model: not with --model, and only with --strategy llm", file=sys.stderr)
        return 2
    wall = None
    if a.max_wall_s is not None:
        if not (a.max_wall_s.isascii() and a.max_wall_s.isdigit() and 1 <= int(a.max_wall_s) <= MAX_WALL_S):
            print(f"refused: --max-wall-s must be whole seconds 1..{MAX_WALL_S}, got {a.max_wall_s!r}", file=sys.stderr)
            return 2
        wall = int(a.max_wall_s)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    try:
        doc = build_config(
            index,
            scenario_id,
            controls=a.controls,
            strategy=a.strategy,
            model=a.model,
            policy=a.policy,
            stamp=stamp,
            profile=a.profile,
            max_wall_s=wall,
        )
    except ValueError as e:  # ProfileError: unknown, unreadable or PLANNED profile
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if a.stack == "fake" or isinstance(stack, FakeStack):
        doc["provenance"] = "SIMULATED" if a.strategy == "llm" else doc["provenance"]
    try:
        cfg = parse_config(doc)
        scenarios = resolve(cfg)
        st = stack or (FakeStack() if a.stack == "fake" else HttpStack())
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / f"{cfg.campaign_id}.config.json").write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        opts = Options(a.out, a.out / "frozen", llm_factory=llm_factory)
        runner = Runner(cfg, st, scenarios, opts)
        print(f"run-one: dev index {index} ({scenario_id}), controls={a.controls}, {a.strategy}, {doc['provenance']}")
        runner.run()
    except ConfigError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except InfraError as e:
        print(f"infrastructure not ready: {e.cls}/{e.code}: {e}", file=sys.stderr)
        return 2 if e.cls == "config" else 1
    rep = summarize(a.out / cfg.campaign_id)
    rep.update(
        {
            "campaign_id": cfg.campaign_id,
            "scenario_id": scenario_id,
            "dev_index": index,
            "provenance": doc["provenance"],
        }
    )
    print(json.dumps(rep, indent=1, sort_keys=True))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
