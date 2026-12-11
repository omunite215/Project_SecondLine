"""Paired live (KG-20 R6): a thin wrapper over the KG-15 runner.

A paired-live campaign is an ordinary KG-15 campaign whose arms differ **only** in `controls`: the same strategy,
model, prompt hash, pressure, budgets and seed schedule (KG-15 seeds are arm-independent, so arms are paired by
scenario and repeat). After the run, `pairing()` links units by (scenario, repeat), asserts that what the agent
actually used (`agent_inputs`) and the seed are equal across arms, and writes `pairing.json` next to the campaign
(under `replay/live/`).
LLM nondeterminism is reported as a distribution over replications, never as one counterfactual.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from sl_eval.replay import CAVEAT, LIVE
from sl_eval.runner.config import ConfigError

JSON = dict[str, Any]
ARM_FIELDS_EXCEPT_CONTROLS = ("strategy", "policy", "model", "repeats", "pressure")
T_EVAL_03_MIN = {"repeats": 5, "scenarios": 3}  # Kunal's Q2 decision: n = 5 per arm on >= 3 scenarios


class PairingError(Exception):
    """Arms are not paired (they differ in more than controls, or a unit is missing)."""


def paired_config(base: JSON, controls: list[str], *, repeats: int = 5, campaign_id: str | None = None) -> JSON:
    """A KG-15 campaign config doc from `base` (a valid config doc with exactly one arm): one arm per controls value,
    identical except for `controls` and `arm_id`."""
    if len(base.get("arms", [])) != 1:
        raise ConfigError("paired_config: base config must have exactly one arm (the arm to pair)")
    if len(controls) < 2 or len(set(controls)) != len(controls):
        raise ConfigError("paired_config: need >= 2 distinct controls values")
    if repeats < 1:
        raise ConfigError("paired_config: repeats must be >= 1")
    doc = copy.deepcopy(base)
    arm = doc["arms"][0]
    stem = arm["arm_id"]
    doc["arms"] = [{**copy.deepcopy(arm), "arm_id": f"{stem}-{c}", "controls": c, "repeats": repeats} for c in controls]
    doc["exploratory"] = True  # E4: paired live is exploratory (Kunal's Q2 decision)
    if campaign_id:
        doc["campaign_id"] = campaign_id
    check_paired(doc)
    return doc


def check_paired(doc: JSON) -> None:
    """Refuse a campaign whose arms differ in anything but `controls` (and their ids)."""
    arms = doc.get("arms", [])
    if len(arms) < 2:
        raise ConfigError("paired live needs >= 2 arms")
    ref = {k: arms[0].get(k) for k in ARM_FIELDS_EXCEPT_CONTROLS}
    for a in arms[1:]:
        got = {k: a.get(k) for k in ARM_FIELDS_EXCEPT_CONTROLS}
        if got != ref:
            diff = sorted(k for k in ARM_FIELDS_EXCEPT_CONTROLS if got[k] != ref[k])
            raise ConfigError(f"paired live arms may differ only in controls; {a.get('arm_id')} also differs in {diff}")
    cs = [a.get("controls") for a in arms]
    if len(set(cs)) != len(cs):
        raise ConfigError("paired live arms must each use different controls")


def _units(campaign_dir: Path) -> list[JSON]:
    out = []
    for m in sorted(campaign_dir.glob("shards/*/units/*/manifest.json")):
        out.append(json.loads(m.read_text(encoding="utf-8")))
    return out


def pairing(campaign_dir: Path, doc: JSON) -> JSON:
    """Link a finished paired-live campaign's units by (scenario, repeat) and write `<campaign_dir>/pairing.json`.
    The CLI runs paired-live campaigns under `<out>/replay/live/`, so they never share a directory with action
    replays (R7)."""
    check_paired(doc)
    arms = [a["arm_id"] for a in doc["arms"]]
    controls = {a["arm_id"]: a["controls"] for a in doc["arms"]}
    groups: dict[tuple[str, int], dict[str, JSON]] = {}
    for m in _units(campaign_dir):
        u = m["unit"]
        groups.setdefault((u["scenario_id"], int(u["repeat"])), {})[u["arm_id"]] = m
    rows: list[JSON] = []
    for (sid, rep), by_arm in sorted(groups.items()):
        missing = sorted(set(arms) - set(by_arm))
        if missing:
            raise PairingError(f"{sid} repeat {rep}: no unit for arms {missing}")
        first = by_arm[arms[0]]
        for a in arms[1:]:
            m = by_arm[a]
            for field in ("seed", "agent_inputs"):
                if m.get(field) != first.get(field):
                    raise PairingError(f"{sid} repeat {rep}: {field} differs between {arms[0]} and {a}")
            if (m.get("hashes") or {}).get("prompt_hash") != (first.get("hashes") or {}).get("prompt_hash"):
                raise PairingError(f"{sid} repeat {rep}: prompt_hash differs between {arms[0]} and {a}")
        rows.append(
            {
                "scenario_id": sid,
                "repeat": rep,
                "seed": first.get("seed"),
                "units": {
                    a: {
                        "unit_id": by_arm[a]["unit"]["unit_id"],
                        "run_id": by_arm[a].get("run_id"),
                        "controls": controls[a],
                        "status": by_arm[a].get("status"),
                        "exclusions": by_arm[a].get("exclusions", []),
                    }
                    for a in arms
                },
            }
        )
    scenarios = sorted({str(r["scenario_id"]) for r in rows})
    reps = min((int(a["repeats"]) for a in doc["arms"]), default=0)
    out = {
        "mode": LIVE,
        "campaign_id": doc["campaign_id"],
        "provenance": doc.get("provenance"),
        "exploratory": True,
        "caveat": CAVEAT[LIVE],
        "arms": [{"arm_id": a, "controls": controls[a]} for a in arms],
        "repeats_per_arm": reps,
        "scenarios": len(scenarios),
        "t_eval_03_size_met": reps >= T_EVAL_03_MIN["repeats"] and len(scenarios) >= T_EVAL_03_MIN["scenarios"],
        "pairs": rows,
    }
    (campaign_dir / "pairing.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return out
