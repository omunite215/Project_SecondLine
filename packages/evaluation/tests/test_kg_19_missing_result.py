"""Om #168 answer (2026-12-13): `missing_result` is F5 exclusion key 8, after insufficient_repeats. A planned unit
with no results line is excluded fail-closed, counted per (metric, arm) and listed; above 2% of planned units in any
arm the campaign result is flagged INCOMPLETE instead of being reported on a silently thinner denominator."""

from __future__ import annotations

import json
from pathlib import Path

from sl_eval.stats import cli as CLI
from sl_eval.stats import metrics_report as MR
from sl_eval.stats.exclude import ExclusionReport, apply
from sl_eval.stats.load import load_campaign
from sl_eval.stats.simulate import SimSpec, simulate


def test_KG_19_missing_result_is_f5_key_8() -> None:
    assert MR.F5_KEYS[-1] == "missing_result"
    assert MR.F5_KEYS.index("insufficient_repeats") == len(MR.F5_KEYS) - 2


def test_KG_19_missing_result_over_two_percent_flags_incomplete(tmp_path: Path) -> None:
    us = load_campaign(simulate(SimSpec(n_scenarios=10, repeats=2), tmp_path)).units
    arm = us[0].arm_id
    in_arm = [u for u in us if u.arm_id == arm]
    planned = [u.key for u in us]
    ex_all = apply(us, planned)
    assert not ex_all.incomplete()
    assert ex_all.missing_result_by_arm()[arm] == {
        "missing": 0,
        "planned": len(in_arm),
        "rate": f"0/{len(in_arm)}",
        "incomplete": False,
    }
    dropped = in_arm[0]
    ex = apply([u for u in us if u.key != dropped.key], planned)  # 1 of ~20 planned in this arm > 2%
    row = ex.missing_result_by_arm()[arm]
    assert row["missing"] == 1 and row["incomplete"] is True
    assert ex.incomplete()
    assert ex.by_arm[arm]["missing_result"] == [dropped.key]


def test_KG_19_missing_result_threshold_is_strictly_more_than_two_percent() -> None:
    def rep(missing: int, planned: int) -> ExclusionReport:
        return ExclusionReport(
            included=[],
            by_arm={"off": {"missing_result": [f"k{i}" for i in range(missing)]}},
            planned_by_arm={"off": planned},
        )

    assert rep(1, 50).missing_result_by_arm()["off"]["incomplete"] is False  # exactly 2%
    assert rep(2, 99).missing_result_by_arm()["off"]["incomplete"] is True  # 2.02%
    assert rep(0, 10).incomplete() is False


def test_KG_19_results_json_reports_result_status(tmp_path: Path) -> None:
    out = CLI.run(simulate(SimSpec(n_scenarios=10, repeats=2), tmp_path), tmp_path / "a", b=40, h1_refits=5, env={})
    res = json.loads((out / "results.json").read_text())
    assert res["campaign"]["result_status"] == "COMPLETE"
    assert res["exclusions"]["order"][-1] == "missing_result"
    assert set(res["exclusions"]["missing_result_by_arm"])


def _drop_results_lines(camp: Path) -> None:
    res = camp / "shards" / "1of1" / "results.jsonl"
    lines = res.read_text().splitlines()
    kept = [ln for i, ln in enumerate(lines) if i % 10]  # ~10% of planned units lose their results line (> 2% per arm)
    res.write_text("\n".join(kept) + "\n")


def test_KG_19_incomplete_campaign_is_labelled_and_never_published(tmp_path: Path) -> None:
    """Review #185 follow-up: an INCOMPLETE campaign (missing_result > 2% in an arm) is labelled in the write-up and
    is neither published as metrics_report.json nor flipped to ANALYZED."""
    from test_kg_19_metrics_report import _setup  # same eval-dir fixture as the publish tests

    camp, eval_dir = _setup(tmp_path)
    _drop_results_lines(camp)
    before = (eval_dir / "campaign.json").read_bytes()
    out = tmp_path / "out"
    try:
        CLI.run(camp, out, b=40, h1_refits=5, env={}, results_dir=eval_dir, analyzed_at="2026-12-13T00:00:00Z")
    except MR.PublishRefused as e:
        assert "INCOMPLETE" in str(e)
    else:
        raise AssertionError("an INCOMPLETE campaign must not publish")
    assert not (eval_dir / "metrics_report.json").exists()
    assert (eval_dir / "campaign.json").read_bytes() == before  # never flipped to ANALYZED
    (results,) = out.rglob("results.json")  # local analysis outputs are still written, labelled
    res = json.loads(results.read_text())
    assert res["campaign"]["result_status"] == "INCOMPLETE"
    assert "INCOMPLETE campaign result" in (results.parent / "evaluation-results.md").read_text()


def test_KG_19_complete_campaign_has_no_incomplete_banner(tmp_path: Path) -> None:
    out = CLI.run(simulate(SimSpec(n_scenarios=10, repeats=2), tmp_path), tmp_path / "a", b=40, h1_refits=5, env={})
    assert "INCOMPLETE campaign result" not in (out / "evaluation-results.md").read_text()
