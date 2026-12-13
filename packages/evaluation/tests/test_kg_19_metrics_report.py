"""KG-19 → KG-21 hand-off (plan S2/S3, Om's #133 answer): `make analyze` writes eval 1.2.0 `metrics_report.json` into
the eval results dir and flips that campaign to ANALYZED. Every test fails if its fix is reverted. Data SIMULATED."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sl_eval.api.store import ResultsStore, Schemas
from sl_eval.stats import cli as CLI
from sl_eval.stats import metrics_report as MR
from sl_eval.stats.simulate import SimSpec, simulate

ROOT = Path(__file__).resolve().parents[3]
CONTRACTS = ROOT / "packages" / "contracts"
EVAL_ID = "c0000000-0000-4000-8000-0000000000aa"
AT = "2026-12-12T00:00:00Z"


def _setup(tmp_path: Path, status: str = "COMPLETE", **kw: Any) -> tuple[Path, Path]:
    camp = simulate(SimSpec(n_scenarios=12, repeats=5, **kw), tmp_path / "kg15")
    meta = json.loads((camp / "campaign.json").read_text())
    arms = sorted({line.split("/")[1] for line in meta["planned_units"]})
    eval_dir = tmp_path / "results" / EVAL_ID
    eval_dir.mkdir(parents=True)
    doc = {
        "campaign_id": EVAL_ID,
        "title": "Dev pilot (SIMULATED test)",
        "split": meta["split"],
        "provenance": "SIMULATED",
        "exploratory": True,
        "status": status,
        "config_ref": "experiments/configs/sim.yaml",
        "config_hash": meta["config_hash"],
        "arms": [
            {
                "arm_id": a.replace("-", "_"),
                "strategy": "rules" if a.startswith("rules") else "llm",
                "controls": "off" if a.startswith("rules") else a.split("-")[-1],
            }
            for a in arms
        ],
        "runs_planned": len(meta["planned_units"]),
        "runs_graded": len(meta["planned_units"]),
        "created_at": "2026-12-11T00:00:00Z",
    }
    (eval_dir / "campaign.json").write_text(json.dumps(doc, indent=1))
    return camp, eval_dir


def _run(tmp_path: Path, camp: Path, eval_dir: Path | None) -> Path:
    return CLI.run(camp, tmp_path / "out", b=40, h1_refits=5, env={}, results_dir=eval_dir, analyzed_at=AT)


def test_KG_19_metrics_report_validates_and_the_campaign_flips_to_analyzed(tmp_path: Path) -> None:
    camp, eval_dir = _setup(tmp_path)
    _run(tmp_path, camp, eval_dir)
    rep = json.loads((eval_dir / "metrics_report.json").read_text())
    Schemas(CONTRACTS).check("eval/metrics_report.schema.json", rep, "metrics_report.json")
    assert json.loads((eval_dir / "campaign.json").read_text())["status"] == "ANALYZED"
    store = ResultsStore(eval_dir.parent, Schemas(CONTRACTS))  # KG-21 loads it (exclusions sum checked there too)
    assert store.campaigns[EVAL_ID].metrics is not None
    ids = {m["metric_id"] for m in rep["metrics"]}
    assert ids <= {f"MET-{i:02d}" for i in range(1, 13)} and "MET-07p" not in json.dumps(rep)
    assert all(isinstance(m["estimate"], str) for m in rep["metrics"])  # decimal strings, never JSON numbers
    assert rep["campaign_id"] == EVAL_ID and rep["analyzed_at"] == AT and rep["provenance"] == "SIMULATED"


def test_KG_19_every_metric_row_carries_per_reason_exclusions_and_met08_its_estimator(tmp_path: Path) -> None:
    camp, eval_dir = _setup(tmp_path, exclude_redis=3)
    _run(tmp_path, camp, eval_dir)
    rep = json.loads((eval_dir / "metrics_report.json").read_text())
    rows = rep["metrics"]
    assert any(m["n_excluded"] > 0 for m in rows)
    off_met01 = next(m for m in rows if m["metric_id"] == "MET-01" and m["arm_id"] == "llm_off")
    assert off_met01["exclusions"].get("redis_restart", 0) > 0  # per (metric, arm), not just MET-08's repeats rule
    full_met01 = next(m for m in rows if m["metric_id"] == "MET-01" and m["arm_id"] == "llm_full")
    assert "redis_restart" not in full_met01.get("exclusions", {})  # counted against its own arm only
    for m in rows:
        if m["n_excluded"]:
            assert sum(m["exclusions"].values()) == m["n_excluded"]
            assert set(m["exclusions"]) <= set(MR.F5_KEYS) | {"missing_result"}
        else:
            assert "exclusions" not in m
    met08 = [m for m in rows if m["metric_id"] == "MET-08"]
    assert met08 and all(m["estimator"] == "unbiased_comb" for m in met08)


def test_KG_19_zero_denominator_metrics_are_omitted_with_a_reason(tmp_path: Path) -> None:
    camp, eval_dir = _setup(tmp_path)
    out = _run(tmp_path, camp, eval_dir)
    res = json.loads((out / "results.json").read_text())
    zero = [
        (arm, m)
        for arm, rs in res["secondary"].items()
        for m, v in rs.items()
        if isinstance(v, dict) and v["fraction"] is None
    ]
    rep = json.loads((eval_dir / "metrics_report.json").read_text())
    omitted = {(o["arm"], o["metric"]) for o in res["metrics_report_omitted"]}
    for arm, m in zero:
        assert (arm, m) in omitted
    assert all(o["reason"] for o in res["metrics_report_omitted"])
    assert all(m["estimate"] not in ("n/a", "") for m in rep["metrics"])


def test_KG_19_zero_denominator_row_is_omitted_not_served_as_na() -> None:
    res = {
        "secondary": {
            "llm-off": {
                "MET-01": {
                    "rate": "n/a (0 opportunities)",
                    "fraction": None,
                    "estimate": None,
                    "low": None,
                    "high": None,
                }
            }
        },
        "h3": {},
        "h1": {},
        "h2": {},
    }
    rows, omitted = MR.metric_rows(res, {}, {"llm-off": "llm_off"}, {}, "SIMULATED", True)
    assert rows == [] and omitted == [
        {"arm": "llm-off", "metric": "MET-01", "reason": "zero denominator (0 opportunities)"}
    ]


@pytest.mark.parametrize(
    "mutate,match",
    [
        (lambda d: d.update(config_hash="sha256:" + "e" * 64), "config_hash"),
        (lambda d: d.update(status="RUNNING"), "status"),
        (lambda d: d.update(split="eval"), "split"),
        (lambda d: d.update(arms=d["arms"][:1]), "arm"),
    ],
)
def test_KG_19_publish_refuses_a_mismatched_or_unfinished_eval_campaign(
    tmp_path: Path, mutate: Any, match: str
) -> None:
    camp, eval_dir = _setup(tmp_path)
    doc = json.loads((eval_dir / "campaign.json").read_text())
    mutate(doc)
    (eval_dir / "campaign.json").write_text(json.dumps(doc))
    before = (eval_dir / "campaign.json").read_bytes()
    with pytest.raises(MR.PublishRefused, match=match):
        _run(tmp_path, camp, eval_dir)
    assert not (eval_dir / "metrics_report.json").exists() and (eval_dir / "campaign.json").read_bytes() == before


def test_KG_19_without_a_results_dir_nothing_is_published(tmp_path: Path) -> None:
    camp, eval_dir = _setup(tmp_path)
    _run(tmp_path, camp, None)
    assert not (eval_dir / "metrics_report.json").exists()
    assert json.loads((eval_dir / "campaign.json").read_text())["status"] == "COMPLETE"


def test_KG_19_hypothesis_status_maps_withheld_and_exploratory_honestly() -> None:
    final_no = {"verdict": "NOT_SUPPORTED", "status": "FINAL"}
    withheld = {"verdict": "NOT_SUPPORTED", "status": "NOT CONVERGED (...): verdict withheld"}
    assert MR.hypothesis_status(final_no, confirmatory=True) == "REJECTED"
    assert MR.hypothesis_status(withheld, confirmatory=True) == "INCONCLUSIVE"
    assert MR.hypothesis_status({"verdict": "NOT_TESTABLE"}, confirmatory=True) == "NOT_ANALYZED"
    assert MR.hypothesis_status({"verdict": "SUPPORTED", "status": "FINAL"}, confirmatory=False) == "NOT_ANALYZED"
