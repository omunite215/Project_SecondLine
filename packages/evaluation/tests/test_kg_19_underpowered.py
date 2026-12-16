"""KG-19 + AMENDMENT-2 (2026-12-16): a campaign with fewer scenarios than the registered 200 is reported UNDERPOWERED
at MDE × sqrt(200/n), on H1–H3 and in the generated markdown, before any number. Rules are unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sl_eval.stats import cli
from sl_eval.stats.simulate import SimSpec, simulate


def test_KG_19_S13_REQ_007_forty_scenarios_are_labelled_underpowered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AI_AGENT"):  # the operator's shell (KG-19 S12 guard)
        monkeypatch.delenv(var, raising=False)
    camp = simulate(SimSpec(n_scenarios=40, repeats=2), tmp_path / "sim")
    meta = json.loads((camp / "campaign.json").read_text())
    meta["split"] = "eval"  # as in test_kg_15_i9_exploratory: the eval campaign the amendment applies to
    (camp / "campaign.json").write_text(json.dumps(meta))
    for man in camp.glob("shards/*/units/*/manifest.json"):  # observed I9, as a confirmatory load requires
        m = json.loads(man.read_text())
        if m["controls"] in ("monitor", "full"):
            m["supervisor"]["i9_observed"] = "live"
        man.write_text(json.dumps(m))
    out = cli.run_analysis(camp, tmp_path / "out", b=50) if hasattr(cli, "run_analysis") else None
    if out is None:
        assert cli.main(["analyze", "--campaign", str(camp), "--out", str(tmp_path / "out"), "--b", "50"]) == 0
        out = next((tmp_path / "out").iterdir())
    res = json.loads((out / "results.json").read_text())
    pw = res["power"]
    assert pw["label"] == "UNDERPOWERED" and pw["observed_scenarios"] == 40 and pw["mde_factor_vs_registered"] == 2.24
    for k in ("h1", "h2", "h3"):
        assert res[k]["power_label"].startswith("UNDERPOWERED (AMENDMENT-2: 40 of 200")
    md = (out / "evaluation-results.md").read_text()
    assert md.index("UNDERPOWERED (AMENDMENT-2") < md.lower().index("hypotheses")


def test_KG_19_registered_size_is_not_labelled() -> None:
    assert cli.power_note({f"s{i}" for i in range(200)})["label"] == "AS_REGISTERED"
    assert cli.power_note(set())["label"] == "AS_REGISTERED"


def test_KG_19_a_dev_campaign_is_not_stamped_with_the_amendment(tmp_path: Path) -> None:
    camp = simulate(SimSpec(n_scenarios=20, repeats=1), tmp_path / "sim")
    assert cli.main(["analyze", "--campaign", str(camp), "--out", str(tmp_path / "out"), "--b", "50"]) == 0
    res = json.loads((next((tmp_path / "out").iterdir()) / "results.json").read_text())
    assert res["power"]["label"] == "NOT_APPLICABLE" and "power_label" not in res["h3"]
