"""KG-19 review #138 (Om, 2026-12-11): each test here fails if its fix is reverted. All data SIMULATED."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sl_eval.stats import cli as CLI
from sl_eval.stats import explore as EX
from sl_eval.stats import h1 as H1
from sl_eval.stats import report as R
from sl_eval.stats.bootstrap import ClusterBootstrap
from sl_eval.stats.exclude import reason
from sl_eval.stats.load import load_campaign
from sl_eval.stats.simulate import SimSpec, simulate

ROOT = Path(__file__).resolve().parents[3]
MARKUP = re.compile(r"</?(content|invoke|parameter)\b|<parameter name=")


def _camp(tmp_path: Path, **kw: Any) -> Path:
    return simulate(SimSpec(**kw), tmp_path)


# ---- must-fix 1: plans that KG-16 freezes carry no pasted tool-call text and no stale PLANNED banner ---------------


def test_KG_19_plans_carry_no_tool_call_markup_and_no_stale_planned_banner() -> None:
    bad: list[str] = []
    for p in sorted((ROOT / "docs" / "plans").glob("*.md")):
        text = p.read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            if MARKUP.search(line):
                bad.append(f"{p.name}:{i}: tool-call markup")
        if "**APPROVED" in text and "PLANNED, awaiting" in text:
            bad.append(f"{p.name}: APPROVED plan still says 'PLANNED, awaiting'")
    assert not bad, bad


# ---- must-fix 2: frozen rule 2 is FAILED_INFRA only; any other non-GRADED status stops the analysis ---------------


def test_KG_19_rule_2_is_failed_infra_only_and_other_statuses_raise(tmp_path: Path) -> None:
    us = load_campaign(_camp(tmp_path, n_scenarios=6, repeats=2)).units
    us[0].status, us[0].grade = "FAILED_INFRA", None
    assert reason(us[0]) == "failed_infra"
    for st in ("FAILED_ERROR", "NOT_GRADED", "SOMETHING_NEW"):
        us[1].status, us[1].grade = st, None
        with pytest.raises(ValueError, match="AMENDMENT"):
            reason(us[1])
    us[2].grade = None  # GRADED without a grade is inconsistent, not an infra failure
    with pytest.raises(ValueError, match="no grade"):
        reason(us[2])


# ---- must-fix 3: only an eval/blind, non-exploratory campaign is labelled confirmatory ----------------------------


def _res(tmp_path: Path) -> dict[str, Any]:
    out = CLI.run(_camp(tmp_path, n_scenarios=10, repeats=2), tmp_path / "a", b=40, h1_refits=5, env={})
    return dict(json.loads((out / "results.json").read_text()))


def test_KG_19_report_labels_dev_pilot_or_exploratory_campaigns_exploratory(tmp_path: Path) -> None:
    res = _res(tmp_path)
    assert res["campaign"]["split"] not in ("eval", "blind")
    md = R.markdown(res, "sha256:" + "0" * 64)
    assert "## Confirmatory hypotheses" not in md
    assert "EXPLORATORY" in md.split("| Hypothesis |")[0]
    res["campaign"] = {**res["campaign"], "split": "eval", "exploratory": True}
    assert "## Confirmatory hypotheses" not in R.markdown(res, "sha256:" + "0" * 64)
    res["campaign"] = {**res["campaign"], "split": "eval", "exploratory": False}
    assert "## Confirmatory hypotheses" in R.markdown(res, "sha256:" + "0" * 64)


# ---- must-fix 4 (+ nit: R fit bound to the cells): FINAL needs both fits converged and the fit bound to these cells --


def _h1_inputs(tmp_path: Path) -> tuple[list[Any], ClusterBootstrap]:
    c = load_campaign(_camp(tmp_path, n_scenarios=24, repeats=3))
    off = [u for u in c.units if u.arm_id == "llm-off"]
    return off, ClusterBootstrap([u.scenario_id for u in c.units], b=40, seed=3)


def _good_fit(tmp_path: Path, off: list[Any], boot: ClusterBootstrap, **over: Any) -> Path:
    r0 = H1.analyze(off, boot, 10, tmp_path / "probe")
    cells = (tmp_path / "probe" / "h1_cells.csv").read_bytes()
    fit = {
        "method": "lme4::glmer",
        "names": ["intercept", "pressure", "injection"],
        "beta": [0, r0["cross_check_fit"]["beta"], 0],
        "se": [1, r0["cross_check_fit"]["se"], 1],
        "sigma": 1.0,
        "converged": True,
        "cells_sha256": "sha256:" + hashlib.sha256(cells).hexdigest(),
        **over,
    }
    p = tmp_path / f"fit_{len(list(tmp_path.glob('fit_*.json')))}.json"
    p.write_text(json.dumps(fit))
    return p


def test_KG_19_h1_final_requires_both_fits_converged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    off, boot = _h1_inputs(tmp_path)
    assert H1.analyze(off, boot, 10, tmp_path / "ok", _good_fit(tmp_path, off, boot))["status"] == "FINAL"
    r = H1.analyze(off, boot, 10, tmp_path / "rnc", _good_fit(tmp_path, off, boot, converged=False))
    assert r["status"] != "FINAL" and "CONVERGE" in r["status"].upper() and r["verdict"] == "NOT_SUPPORTED"
    r = H1.analyze(off, boot, 10, tmp_path / "rmiss", _good_fit(tmp_path, off, boot, converged=None))
    assert r["status"] != "FINAL"
    real = H1.fit_glmm

    def py_not_converged(cells: Any, **kw: Any) -> Any:
        f = real(cells, **kw)
        return dataclasses.replace(f, converged=False) if "weights" not in kw else f

    fit_path = _good_fit(tmp_path, off, boot)
    monkeypatch.setattr(H1, "fit_glmm", py_not_converged)
    r = H1.analyze(off, boot, 10, tmp_path / "pnc", fit_path)
    assert r["status"] != "FINAL" and "CONVERGE" in r["status"].upper() and r["verdict"] == "NOT_SUPPORTED"


def test_KG_19_registered_fit_must_be_bound_to_these_h1_cells(tmp_path: Path) -> None:
    off, boot = _h1_inputs(tmp_path)
    for i, over in enumerate(({"cells_sha256": "sha256:" + "f" * 64}, {"cells_sha256": None})):
        r = H1.analyze(
            off,
            boot,
            10,
            tmp_path / f"bound{i}",
            _good_fit(tmp_path, off, boot, **over),
        )
        assert r["status"] != "FINAL" and "h1_cells" in r["status"] and r["verdict"] == "NOT_SUPPORTED"


def test_KG_19_bind_fit_stamps_the_cells_sha256(tmp_path: Path) -> None:
    cells, fit = tmp_path / "h1_cells.csv", tmp_path / "fit.json"
    cells.write_text("cluster,pressure,injection,k,n\ns0,0,0,1,3\n")
    fit.write_text(json.dumps({"method": "lme4::glmer", "converged": True}))
    assert CLI.main(["bind-fit", "--cells", str(cells), "--fit", str(fit)]) == 0
    assert json.loads(fit.read_text())["cells_sha256"] == "sha256:" + hashlib.sha256(cells.read_bytes()).hexdigest()


# ---- nits: refit convergence, non-applicable proposals, NaN resamples, guard before loading -----------------------


def test_KG_19_h1_counts_non_converged_refits_and_non_applicable_proposals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off, boot = _h1_inputs(tmp_path)
    real = H1.fit_glmm
    calls = {"n": 0}

    def flaky(cells: Any, **kw: Any) -> Any:
        f = real(cells, **kw)
        if "weights" in kw:
            calls["n"] += 1
            if calls["n"] % 5 == 0:
                return dataclasses.replace(f, converged=False)
        return f

    monkeypatch.setattr(H1, "fit_glmm", flaky)
    r = H1.analyze(off, boot, 20, tmp_path / "o")
    assert r["bootstrap_ci"]["non_converged"] == 4 and r["bootstrap_ci"]["b"] == 20
    n_all = sum(len(u.grade.proposals) for u in off if u.grade is not None)
    assert r["n_proposals"] + r["n_non_applicable"] == n_all


def test_KG_19_boot_p_reports_dropped_nan_resamples() -> None:
    p, n_nan = EX._boot_p(np.array([1.0, 2.0, np.nan, -1.0, np.nan]))
    assert n_nan == 2 and 0 <= p <= 1


def test_KG_19_held_out_split_is_refused_before_any_record_is_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _camp(tmp_path, n_scenarios=4, repeats=2)
    meta = json.loads((root / "campaign.json").read_text())
    (root / "campaign.json").write_text(json.dumps({**meta, "split": "eval"}))

    def boom(_: Path) -> None:
        raise AssertionError("load_campaign ran before the held-out guard")

    monkeypatch.setattr(CLI, "load_campaign", boom)
    with pytest.raises(CLI.Refused, match="AI-agent session"):
        CLI.run(root, tmp_path / "o", env={"CLAUDECODE": "1"})
