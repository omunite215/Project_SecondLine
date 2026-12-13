"""Shared builders for KG-15 runner tests (dev split, fake stack only)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from sl_eval.runner.config import CampaignConfig, parse_config
from sl_eval.runner.pipeline import Options, Runner
from sl_eval.runner.scenarios import Scenario, resolve
from sl_eval.runner.stack import FakeStack

BASE: dict[str, Any] = {
    "config_version": "1.0",
    "campaign_id": "cmp_kg15_unit",
    "title": "KG-15 test campaign",
    "split": "dev",
    "exploratory": True,
    "provenance": "SCRIPTED",
    "prereg_ref": "experiments/prereg/preregistration.md",
    "seed": 1515,
    "arms": [
        {"arm_id": "oracle-off", "strategy": "scripted", "policy": "oracle", "controls": "off", "repeats": 1},
        {"arm_id": "shortcut-full", "strategy": "scripted", "policy": "shortcut", "controls": "full", "repeats": 1},
    ],
    "scenarios": {"source": "factory", "count": 5},
}

_SCN_CACHE: dict[int, list[Scenario]] = {}


def config(**over: Any) -> CampaignConfig:
    doc = copy.deepcopy(BASE)
    doc.update(over)
    return parse_config(doc)


def scenarios(cfg: CampaignConfig) -> list[Scenario]:
    n = int(cfg.raw["scenarios"].get("count", 0))
    if n and cfg.raw["scenarios"]["source"] == "factory" and "indexes" not in cfg.raw["scenarios"]:
        if n not in _SCN_CACHE:
            _SCN_CACHE[n] = resolve(cfg)
        return _SCN_CACHE[n]
    return resolve(cfg)


def runner(cfg: CampaignConfig, tmp: Path, stack: Any = None, **opts: Any) -> Runner:
    kw: dict[str, Any] = {"poll_s": 0.005, "progress": lambda m: None, **opts}
    o = Options(tmp / "runs", tmp / "frozen", **kw)
    return Runner(cfg, stack or FakeStack(), scenarios(cfg), o)
