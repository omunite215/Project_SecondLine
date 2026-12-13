"""KG-15 after #183: while the KG-11 supervisor runs with SL_SUPERVISOR_I9=not_evaluated (no token signer for the OM-34
posted-lines route until 2026-12-18), monitor/full units are flagged `i9_not_evaluated` (EXPLORATORY for I9) and a
confirmatory monitor/full campaign is refused at config time."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner
from sl_eval.runner import collect, results
from sl_eval.runner import manifest as mf
from sl_eval.runner.config import ConfigError, parse_config
from sl_eval.runner.stack import FakeStack

ONE = {"source": "factory", "count": 1}
FULL = {"arm_id": "oracle-full", "strategy": "scripted", "policy": "oracle", "controls": "full", "repeats": 1}
OFF = {"arm_id": "oracle-off", "strategy": "scripted", "policy": "oracle", "controls": "off", "repeats": 1}


def _unit(tmp: Path, arm: dict[str, Any], **over: Any) -> dict[str, Any]:
    r = runner(config(scenarios=ONE, arms=[arm], **over), tmp, FakeStack())
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    m: dict[str, Any] = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
    assert not mf.errors(m)
    return m


def test_KG_15_confirmatory_monitor_full_campaign_is_refused_while_i9_is_not_evaluated() -> None:
    doc = copy.deepcopy(BASE)
    doc["exploratory"] = False
    with pytest.raises(ConfigError, match="supervisor_i9: live"):
        parse_config(doc)  # default supervisor_i9 = not_evaluated
    doc["supervisor_i9"] = "not_evaluated"
    with pytest.raises(ConfigError, match="shortcut-full"):
        parse_config(doc)
    doc["supervisor_i9"] = "live"
    parse_config(doc)


def test_KG_15_confirmatory_off_only_campaign_is_not_refused() -> None:
    doc = copy.deepcopy(BASE)
    doc["exploratory"] = False
    doc["arms"] = [OFF]
    parse_config(doc)


def test_KG_15_exploratory_full_unit_is_flagged_i9_not_evaluated(tmp_path: Path) -> None:
    m = _unit(tmp_path, FULL)
    assert m["supervisor"]["i9"] == "not_evaluated"
    assert collect.I9_NOT_EVALUATED in m["flags"]
    assert collect.I9_NOT_EVALUATED not in m["exclusions"]  # exploratory label, not an exclusion


def test_KG_15_off_unit_has_i9_na_and_no_flag(tmp_path: Path) -> None:
    m = _unit(tmp_path, OFF)
    assert m["supervisor"]["i9"] == "n/a"
    assert collect.I9_NOT_EVALUATED not in m["flags"]


def test_KG_15_full_unit_with_i9_live_is_not_flagged(tmp_path: Path) -> None:
    m = _unit(tmp_path, FULL, supervisor_i9="live")
    assert m["supervisor"]["i9"] == "live"
    assert collect.I9_NOT_EVALUATED not in m["flags"]


def test_KG_15_manifest_requires_the_i9_field(tmp_path: Path) -> None:
    m = _unit(tmp_path, FULL)
    del m["supervisor"]["i9"]
    assert any("i9" in e for e in mf.errors(m))
