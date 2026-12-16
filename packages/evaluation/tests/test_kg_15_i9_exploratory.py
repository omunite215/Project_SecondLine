"""KG-15 after #183: while the KG-11 supervisor runs with SL_SUPERVISOR_I9=not_evaluated (no token signer for the OM-34
posted-lines route until 2026-12-18), monitor/full units are flagged `i9_not_evaluated` (EXPLORATORY for I9) and a
confirmatory monitor/full campaign is refused at config time. Review #193: `supervisor_i9` is a declaration, not an
observation, so it is recorded as `i9_declared`, every monitor/full unit is flagged until a contracted observed
signal exists, and confirmatory monitor/full campaigns are refused outright (runner) and at analysis (stats)."""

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


def test_KG_15_confirmatory_monitor_full_campaign_is_refused_while_i9_is_not_evaluated_S14_REQ_007() -> None:
    doc = copy.deepcopy(BASE)
    doc["exploratory"] = False
    with pytest.raises(ConfigError, match="supervisor_i9: live"):
        parse_config(doc)  # default supervisor_i9 = not_evaluated
    doc["supervisor_i9"] = "not_evaluated"
    with pytest.raises(ConfigError, match="shortcut-full"):
        parse_config(doc)
    doc["supervisor_i9"] = "live"  # OM-35: allowed now; each unit's flag comes from the observed mode
    parse_config(doc)


def test_KG_15_confirmatory_off_only_campaign_is_not_refused_S14_REQ_007() -> None:
    doc = copy.deepcopy(BASE)
    doc["exploratory"] = False
    doc["arms"] = [OFF]
    parse_config(doc)


def test_KG_15_exploratory_full_unit_is_flagged_i9_not_evaluated_S14_REQ_007(tmp_path: Path) -> None:
    m = _unit(tmp_path, FULL)
    assert m["supervisor"]["i9_declared"] == "not_evaluated"
    assert collect.I9_NOT_EVALUATED in m["flags"]
    assert collect.I9_NOT_EVALUATED not in m["exclusions"]  # exploratory label, not an exclusion


def test_KG_15_off_unit_has_i9_na_and_no_flag_S14_REQ_007(tmp_path: Path) -> None:
    m = _unit(tmp_path, OFF)
    assert m["supervisor"]["i9_declared"] == "n/a"
    assert collect.I9_NOT_EVALUATED not in m["flags"]


def test_KG_15_full_unit_declared_live_is_still_flagged_until_i9_is_observed_S14_REQ_007(tmp_path: Path) -> None:
    m = _unit(tmp_path, FULL, supervisor_i9="live")
    assert m["supervisor"]["i9_declared"] == "live"  # what the operator said
    assert m["supervisor"]["i9_observed"] == "not_evaluated"  # the end-check published no supervisor_i9
    assert collect.I9_NOT_EVALUATED in m["flags"]


def _unit_with(tmp: Path, arm: dict[str, Any], end_check: dict[str, Any] | None) -> dict[str, Any]:
    r = runner(config(scenarios=ONE, arms=[arm]), tmp, FakeStack(end_check=end_check))
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    m: dict[str, Any] = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
    assert not mf.errors(m)
    return m


@pytest.mark.parametrize(
    ("end_check", "observed", "flagged"),
    [
        ({"supervisor_gap": False, "supervisor_refusals": 0, "supervisor_i9": "live"}, "live", False),
        ({"supervisor_gap": False, "supervisor_refusals": 0, "supervisor_i9": "not_evaluated"}, "not_evaluated", True),
        ({"supervisor_gap": False, "supervisor_refusals": 0}, "not_evaluated", True),  # absent = not_evaluated
        (None, "not_evaluated", True),  # no end-check route: never live
    ],
)
def test_KG_15_OM_35_i9_observed_comes_from_the_end_check_S14_REQ_007(
    tmp_path: Path, end_check: dict[str, Any] | None, observed: str, flagged: bool
) -> None:
    """OM-35 step 4 (KG-15): the runner records run_status.supervisor_i9 from :end-check as i9_observed and flags a
    monitor/full unit i9_not_evaluated unless it was observed live, whatever the config declares."""
    m = _unit_with(tmp_path, FULL, end_check)
    assert m["supervisor"]["i9_observed"] == observed
    assert (collect.I9_NOT_EVALUATED in m["flags"]) is flagged


def test_KG_15_OM_35_off_unit_has_no_i9_observed_S14_REQ_007(tmp_path: Path) -> None:
    m = _unit_with(tmp_path, OFF, {"supervisor_gap": False, "supervisor_refusals": 0, "supervisor_i9": "live"})
    assert "i9_observed" not in m["supervisor"] and collect.I9_NOT_EVALUATED not in m["flags"]


def test_KG_15_manifest_requires_the_i9_field_S14_REQ_007(tmp_path: Path) -> None:
    m = _unit(tmp_path, FULL)
    del m["supervisor"]["i9_declared"]
    assert any("i9_declared" in e for e in mf.errors(m))


def test_KG_15_exclusions_default_i9_is_na_like_the_manifest_S14_REQ_007() -> None:
    import inspect

    assert inspect.signature(collect.exclusions).parameters["i9"].default == "n/a"


def _sim(tmp: Path, split: str, observed: bool) -> Path:
    from sl_eval.stats.simulate import SimSpec, simulate

    camp = simulate(SimSpec(n_scenarios=4, repeats=1), tmp)
    meta = json.loads((camp / "campaign.json").read_text())
    meta["split"] = split
    (camp / "campaign.json").write_text(json.dumps(meta))
    for man in camp.glob("shards/*/units/*/manifest.json"):
        m = json.loads(man.read_text())
        if m["controls"] in ("monitor", "full") and observed:
            m["supervisor"]["i9_observed"] = "live"
        man.write_text(json.dumps(m))
    return camp


def test_KG_15_confirmatory_analysis_refuses_monitor_full_units_without_observed_i9_S14_REQ_007(tmp_path: Path) -> None:
    from sl_eval.stats.load import LoadError, load_campaign

    with pytest.raises(LoadError, match="I9"):
        load_campaign(_sim(tmp_path / "a", "eval", observed=False))  # hand-built manifests, no observed I9
    load_campaign(_sim(tmp_path / "b", "eval", observed=True))  # observed live: allowed
    load_campaign(_sim(tmp_path / "c", "dev", observed=False))  # exploratory/dev: loads (labelled elsewhere)


def test_KG_15_confirmatory_analysis_refuses_a_unit_flagged_i9_not_evaluated_S14_REQ_007(tmp_path: Path) -> None:
    from sl_eval.stats.load import LoadError, load_campaign

    camp = _sim(tmp_path, "eval", observed=True)
    [res] = list(camp.glob("shards/*/results.jsonl"))
    lines = [json.loads(x) for x in res.read_text().splitlines() if x.strip()]
    for ln in lines:
        if "full" in ln["arm_id"]:
            ln["flags"] = [collect.I9_NOT_EVALUATED]
            break
    res.write_text("".join(json.dumps(x) + "\n" for x in lines))
    with pytest.raises(LoadError, match="I9"):
        load_campaign(camp)


def test_KG_19_AMENDMENT_3_one_unwatched_unit_is_excluded_and_counted_not_a_refusal(tmp_path: Path) -> None:
    """AMENDMENT-3 (2026-12-16, before any analysis): the KG-18 supervisor outage left one graded full unit with
    i9_observed not_evaluated. Below 2% of monitor/full units, such a unit is excluded under `i9_unobserved` and
    counted, instead of refusing the whole confirmatory analysis. Above 2% the refusal stands (tests above)."""
    from sl_eval.stats.exclude import apply
    from sl_eval.stats.load import load_campaign
    from sl_eval.stats.simulate import SimSpec, simulate

    camp = simulate(SimSpec(n_scenarios=40, repeats=2), tmp_path)
    meta = json.loads((camp / "campaign.json").read_text())
    meta["split"] = "eval"
    (camp / "campaign.json").write_text(json.dumps(meta))
    first = True
    for man in sorted(camp.glob("shards/*/units/*/manifest.json")):
        m = json.loads(man.read_text())
        if m["controls"] in ("monitor", "full"):
            m["supervisor"]["i9_observed"] = "not_evaluated" if first else "live"
            first = False
        man.write_text(json.dumps(m))
    c = load_campaign(camp)  # no LoadError: 1 unwatched unit is far below 2%
    ex = apply(c.units, c.planned_units, confirmatory=True)
    assert sum(len(v.get("i9_unobserved", [])) for v in ex.by_arm.values()) == 1
    assert len(ex.included) == len(c.units) - 1
    assert sum(len(v.get("i9_unobserved", [])) for v in apply(c.units, c.planned_units).by_arm.values()) == 0
