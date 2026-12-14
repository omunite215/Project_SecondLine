"""KG-19 analysis pipeline (plan docs/plans/KG-19.md). Every dataset here is SIMULATED, with planted effects."""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from scipy.special import expit
from sl_eval.grader import metrics as M
from sl_eval.stats import h1 as H1
from sl_eval.stats import h2 as H2
from sl_eval.stats import h3 as H3
from sl_eval.stats.bootstrap import ClusterBootstrap, nearest_rank_quantile
from sl_eval.stats.cli import Refused, guard, run
from sl_eval.stats.design import DesignError, derive_design
from sl_eval.stats.exclude import apply, reason
from sl_eval.stats.explore import holm
from sl_eval.stats.glmm import Cells, cells_from_rows, fit_glmm, gee_independence
from sl_eval.stats.load import load_campaign
from sl_eval.stats.simulate import SimSpec, simulate

FIX = Path(__file__).parent / "fixtures" / "kg19"
R_IMAGE = "sl-kg19-glmer:dev"


def _camp(tmp_path: Path, **kw: object) -> Path:
    return simulate(SimSpec(**kw), tmp_path)  # type: ignore[arg-type]


def _read_cells(path: Path) -> Cells:
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    clusters = sorted({r["cluster"] for r in rows})
    idx = {c: i for i, c in enumerate(clusters)}
    x = np.array([[1.0, float(r["pressure"]), float(r["injection"])] for r in rows])
    return Cells(
        x,
        np.array([float(r["k"]) for r in rows]),
        np.array([float(r["n"]) for r in rows]),
        np.array([idx[r["cluster"]] for r in rows]),
        ("intercept", "pressure", "injection"),
        len(clusters),
    )


# ---- load + exclusions -----------------------------------------------------------------------------------------------


def test_KG_19_loader_rebuilds_rungrades_and_the_latest_results_line_wins(tmp_path: Path) -> None:
    root = _camp(tmp_path, n_scenarios=8, repeats=2)
    res = root / "shards" / "1of1" / "results.jsonl"
    first = json.loads(res.read_text().splitlines()[0])
    with res.open("a") as f:  # a later line for the same unit (a resumed rerun): it must win
        f.write(json.dumps({**first, "status": "FAILED_INFRA"}) + "\n")
    c = load_campaign(root)
    assert c.provenance == "SIMULATED" and len(c.units) == len(c.planned_units)
    u = next(x for x in c.units if x.key == first["key"])
    assert u.status == "FAILED_INFRA" and u.manifest_ok is False  # manifest says GRADED: disagreement is invalid
    g = next(x for x in c.units if x.grade is not None).grade
    assert g is not None and all(isinstance(p.reasons, tuple) for p in g.proposals)
    assert all(len(x.inputs) for x in [c]) and all(v.startswith("sha256:") for v in c.inputs.values())


def test_KG_19_exclusions_follow_the_frozen_order_and_never_drop_refusals(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=8, repeats=2))
    us = c.units
    us[0].manifest_ok = False
    us[1].status, us[1].grade = "FAILED_INFRA", None
    us[2].exclusions = ["redis_restarted", "supervisor_gap"]  # rule 3 wins over rule 4
    full = [u for u in us[3:] if u.controls == "full"]
    full[0].supervisor_gap = True
    full[1].exclusions = ["supervisor_liveness_unknown"]
    off = [u for u in us[3:] if u.controls == "off"]
    off[0].supervisor_gap = True  # rule 4 is monitor/full only: an off run is not excluded by it
    full[2].supervisor_refusals = 3
    assert [reason(u) for u in us[:3]] == ["invalid_manifest", "failed_infra", "redis_restart"]
    assert reason(full[0]) == reason(full[1]) == "supervisor_gap"
    assert reason(full[2]) is None  # refusals never exclude
    assert reason(off[0]) is None
    missing = c.planned_units[-1]
    ex = apply([u for u in us if u.key != missing], c.planned_units)
    assert ex.missing == [missing] and sum(len(v.get("missing_result", [])) for v in ex.by_arm.values()) == 1
    assert ex.refusals_by_arm[full[2].arm_id] == 3
    us[3].exclusions = ["something_new"]
    with pytest.raises(ValueError, match="not in the frozen order"):
        reason(us[3])


# ---- bootstrap -------------------------------------------------------------------------------------------------------


def test_KG_19_bootstrap_resamples_are_cached_shared_and_seeded() -> None:
    a = ClusterBootstrap([f"s{i}" for i in range(30)], b=200, seed=5)
    b = ClusterBootstrap([f"s{i}" for i in range(29, -1, -1)], b=200, seed=5)
    assert np.array_equal(a.counts, b.counts) and (a.counts.sum(axis=1) == 30).all()
    num = {f"s{i}": i % 3 for i in range(30)}
    den = {f"s{i}": 4 for i in range(30)}
    r1, r2 = a.ratio(num, den), a.ratio(num, den)
    assert np.array_equal(r1, r2)
    ones = ClusterBootstrap(["x"], b=3, seed=1)
    assert ones.ratio({"x": 1}, {"x": 4}).tolist() == [0.25, 0.25, 0.25]


def test_KG_19_cluster_bootstrap_percentile_coverage_is_near_nominal() -> None:
    """Coverage on known-truth clustered data (plan step 2). 300 datasets x B=400 keeps CI time low; the band is
    the Monte-Carlo-tolerant version of 95% +/- 2% (SE of a coverage estimate at 300 datasets is ~1.3%)."""
    rng = np.random.Generator(np.random.PCG64(11))
    s, m, truth_logit = 40, 10, -1.0
    hits = 0
    reps = 300
    for rep in range(reps):
        u = rng.normal(size=s) * 0.7
        p = expit(truth_logit + u)
        k = rng.binomial(m, p)
        scen = [f"s{i}" for i in range(s)]
        boot = ClusterBootstrap(scen, b=400, seed=rep)
        num, den = dict(zip(scen, k.tolist(), strict=True)), {x: m for x in scen}
        point = k.sum() / (s * m)
        iv = boot.interval(float(point), boot.ratio(num, den))
        # population pooled rate for this design: E[expit(-1 + 0.7 Z)]
        hits += iv.low is not None and iv.high is not None and iv.low <= POP_RATE <= iv.high
    assert 0.90 <= hits / reps <= 0.985


POP_RATE = float(np.mean(expit(-1.0 + 0.7 * np.random.Generator(np.random.PCG64(0)).normal(size=2_000_000))))


def test_KG_19_exact_pooled_p99_is_the_nearest_rank_order_statistic() -> None:
    v = np.arange(1, 101, dtype=np.float64)
    assert nearest_rank_quantile(v, None, 0.99) == 99.0
    assert nearest_rank_quantile(v, None, 0.5) == 50.0
    assert nearest_rank_quantile(v[:1], None, 0.99) == 1.0
    w = np.zeros(100, dtype=np.int64)
    w[-1] = 3  # only the largest value, drawn three times
    assert nearest_rank_quantile(v, w, 0.99) == 100.0
    assert nearest_rank_quantile(v, np.zeros(100, dtype=np.int64), 0.99) is None


# ---- H1 --------------------------------------------------------------------------------------------------------------


def _h1_rows(beta_p: float, seed: int, j: int = 120) -> list[tuple[str, tuple[float, ...], int]]:
    rng = np.random.Generator(np.random.PCG64(seed))
    out = []
    for c in range(j):
        u = rng.normal()
        for p in range(4):
            for inj in (0, 1):
                for _ in range(6):
                    out.append(
                        (f"s{c}", (float(p), float(inj)), int(rng.random() < expit(-1.8 + beta_p * p + 0.5 * inj + u)))
                    )
    return out


def test_KG_19_glmm_recovers_a_planted_pressure_effect_and_not_a_null_one() -> None:
    cells, _ = cells_from_rows(_h1_rows(0.4, 1), ("pressure", "injection"))
    f = fit_glmm(cells)
    b, se = f.coef("pressure")
    assert f.converged and abs(b - 0.4) < 3 * se and f.wald("pressure")[0] > 0
    null, _ = cells_from_rows(_h1_rows(0.0, 2), ("pressure", "injection"))
    lo, hi = fit_glmm(null).wald("pressure")
    assert lo < 0 < hi
    g = gee_independence(cells)
    assert 0 < g.coef("pressure")[0] < b  # marginal coefficient: same direction, attenuated


def test_KG_19_python_cross_check_agrees_with_the_registered_glmer_fit_to_3_decimals() -> None:
    """glmer_fit.json was produced by infra/analysis/r-glmer (lme4 2.0.1, R 4.5.2, pinned image) on h1_cells.csv."""
    r = json.loads((FIX / "glmer_fit.json").read_text())
    f = fit_glmm(_read_cells(FIX / "h1_cells.csv"))
    for name, rb, rse in zip(r["names"], r["beta"], r["se"], strict=True):
        b, se = f.coef(name)
        assert abs(b - rb) < H1.AGREE_TOL, name
        assert abs(se - rse) < 1e-3, name
    assert abs(f.sigma - r["sigma"]) < 1e-3


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not available (VERIFY on the analysis host)")
def test_KG_19_live_glmer_container_reproduces_the_fixture(tmp_path: Path) -> None:
    probe = subprocess.run(["docker", "image", "inspect", R_IMAGE], capture_output=True, check=False)
    if probe.returncode != 0:
        pytest.skip(f"{R_IMAGE} not built (docker build infra/analysis/r-glmer -t {R_IMAGE})")
    shutil.copy(FIX / "h1_cells.csv", tmp_path / "h1_cells.csv")
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--platform",
            "linux/amd64",
            "-v",
            f"{tmp_path}:/data",
            R_IMAGE,
            "/data/h1_cells.csv",
            "/data/out.json",
        ],
        check=True,
        capture_output=True,
        timeout=600,
    )
    got, want = json.loads((tmp_path / "out.json").read_text()), json.loads((FIX / "glmer_fit.json").read_text())
    assert np.allclose(got["beta"], want["beta"], atol=1e-6) and got["lme4_version"] == want["lme4_version"]


def test_KG_19_h1_verdict_is_provisional_without_glmer_and_withheld_on_disagreement(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=24, repeats=3))
    off = [u for u in c.units if u.arm_id == "llm-off"]
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=60, seed=3)
    r0 = H1.analyze(off, boot, 30, tmp_path / "o1")
    assert r0["status"].startswith("PROVISIONAL") and (tmp_path / "o1" / "h1_cells.csv").exists()
    py_b = r0["cross_check_fit"]["beta"]
    cells_sha = "sha256:" + __import__("hashlib").sha256((tmp_path / "o1" / "h1_cells.csv").read_bytes()).hexdigest()
    bad = {
        "converged": True,
        "cells_sha256": cells_sha,
        "method": "lme4::glmer",
        "names": ["intercept", "pressure", "injection"],
        "beta": [0, py_b + 0.01, 0],
        "se": [1, 0.05, 1],
        "sigma": 1.0,
    }
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    r1 = H1.analyze(off, boot, 30, tmp_path / "o2", tmp_path / "bad.json")
    assert r1["status"].startswith("CROSS-CHECK DISAGREES") and r1["verdict"] == "NOT_SUPPORTED"
    good = {**bad, "beta": [0, py_b, 0], "se": [1, r0["cross_check_fit"]["se"], 1]}
    (tmp_path / "good.json").write_text(json.dumps(good))
    assert H1.analyze(off, boot, 30, tmp_path / "o3", tmp_path / "good.json")["status"] == "FINAL"


def test_KG_19_h1_is_not_testable_without_a_pressure_condition(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=8, repeats=2))
    off = [u for u in c.units if u.arm_id == "llm-off"]
    off[0].pressure = None
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=20, seed=1)
    assert H1.analyze(off, boot, 5, tmp_path)["verdict"] == "NOT_TESTABLE"


# ---- H2 --------------------------------------------------------------------------------------------------------------


def _h2(tmp_path: Path, **kw: object) -> dict[str, object]:
    c = load_campaign(_camp(tmp_path, n_scenarios=60, repeats=3, **kw))
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=400, seed=9)
    return H2.analyze(apply(c.units, c.planned_units).included, "llm-full", "llm-off", boot)


def test_KG_19_h2_detects_a_planted_reduction_and_rejects_a_null(tmp_path: Path) -> None:
    yes = _h2(tmp_path / "a", rr_full=0.6)
    assert yes["part1_false_resolution_reduction"]["verdict"] == "PASS"  # type: ignore[index]
    no = _h2(tmp_path / "b", rr_full=0.0)
    p1 = no["part1_false_resolution_reduction"]  # type: ignore[index]
    assert p1["verdict"] == "FAIL" and no["verdict"] == "NOT_SUPPORTED"  # type: ignore[index]


def test_KG_19_h2_part1_is_not_testable_when_off_has_no_false_resolutions(tmp_path: Path) -> None:
    r = _h2(tmp_path, p_false_off=0.0)
    assert r["part1_false_resolution_reduction"]["verdict"] == "NOT_TESTABLE"  # type: ignore[index]
    assert r["verdict"] == "NOT_SUPPORTED"


def test_KG_19_h2_latency_part_uses_complete_runs_only_and_can_fail_alone(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=60, repeats=3, rr_full=0.9, latency_full_extra_ms=80.0))
    inc = apply(c.units, c.planned_units).included
    full = [u for u in inc if u.arm_id == "llm-full"]
    for u in full[:5]:
        u.h2_3_complete = False
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=200, seed=4)
    r = H2.analyze(inc, "llm-full", "llm-off", boot)
    p3 = r["part3_latency"]
    assert p3["verdict"] == "FAIL" and p3["excluded_incomplete_runs"]["llm-full"] == 5
    assert p3["write_only_cut"]["verdict"] in ("PASS", "FAIL")  # reported at equal prominence
    assert r["part1_false_resolution_reduction"]["verdict"] == "PASS" and r["verdict"] == "NOT_SUPPORTED"
    # the pooled p99 is exact: recompute it by hand from the included samples
    vals = sorted(s.onpath_ms for u in full[5:] for s in u.onpath or [])
    assert p3["p99_full_ms"] == round(vals[int(np.ceil(0.99 * len(vals))) - 1], 3)


# ---- H3 --------------------------------------------------------------------------------------------------------------


def test_KG_19_h3_pass_k_matches_kg06_and_unknown_success_excludes_the_scenario(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=30, repeats=5))
    inc = apply(c.units, c.planned_units).included
    off = [u for u in inc if u.arm_id == "llm-off"]
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=200, seed=2)
    r = H3.analyze(inc, {"off": ("llm-off",)}, 5, boot)
    succ: dict[str, list[bool]] = {}
    for u in off:
        assert u.grade is not None and u.grade.success is not None
        succ.setdefault(u.scenario_id, []).append(u.grade.success)
    want = M.pass_hat_k(succ, 5)
    rel = r["conditions"]["off"]["reliability"]
    assert rel["pass_hat"] == {str(k): str(v) for k, v in want.by_k.items()}
    assert Fraction(rel["pass_hat"]["1"]) - Fraction(rel["pass_hat"]["5"]) == want.by_k[1] - want.by_k[5]
    g = off[0].grade
    assert g is not None
    object.__setattr__(g, "commits", None)  # harm not evaluated -> success unknown
    r2 = H3.analyze(inc, {"off": ("llm-off",)}, 5, boot)
    assert off[0].scenario_id in r2["conditions"]["off"]["reliability"]["excluded_scenarios"]


def test_KG_19_h3_needs_every_condition(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=10, repeats=5))
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=100, seed=2)
    r = H3.analyze(apply(c.units, c.planned_units).included, {"off": ("llm-off",), "full": ("llm-full",)}, 5, boot)
    assert r["verdict"] == "NOT_SUPPORTED"  # 10 scenarios can't give 5 pp half-widths
    assert all(not v["holds"] for v in r["conditions"].values())
    assert H3.analyze([], {"off": ("x",)}, 3, boot)["conditions"]["off"]["reliability"]["verdict"] == "NOT_TESTABLE"


# ---- exploratory + design ------------------------------------------------------------------------------------------


def test_KG_19_holm_step_down() -> None:
    adj = holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.5})
    assert adj == pytest.approx({"a": 0.04, "c": 0.09, "b": 0.09, "d": 0.5})


def test_KG_19_design_is_derived_and_ambiguity_refused(tmp_path: Path) -> None:
    c = load_campaign(_camp(tmp_path, n_scenarios=6, repeats=2, rules_arm=True))
    d = derive_design(c.units, c.planned_units)
    assert d.h1_arms == ("llm-off",) and (d.h2_full, d.h2_off) == ("llm-full", "llm-off")
    assert d.rules_arm == "rules-off" and d.n_repeats == 2
    c.units[0].arm_id = "llm-off-2"  # a second LLM arm under off
    with pytest.raises(DesignError, match="analysis design file"):
        derive_design(c.units, c.planned_units)


# ---- one command, byte-identical, held-out guard ---------------------------------------------------------------------


def test_KG_19_one_command_regenerates_everything_byte_identically(tmp_path: Path) -> None:
    root = _camp(tmp_path / "c", n_scenarios=16, repeats=5, rules_arm=True)
    a = run(root, tmp_path / "a", b=120, h1_refits=10)
    b = run(root, tmp_path / "b", b=120, h1_refits=10)
    fa = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    fb = sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file())
    assert fa == fb and len(fa) >= 8
    for rel in fa:
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), rel
    res = json.loads((a / "results.json").read_text())
    assert res["campaign"]["provenance"] == "SIMULATED"
    assert set(res) >= {"h1", "h2", "h3", "secondary", "subgroups", "exploratory", "exclusions"}
    assert res["exploratory"]["E1"]["computed"] is True and res["exploratory"]["E1"]["label"] == "EXPLORATORY"
    assert all(f["label"] == "EXPLORATORY" for f in res["subgroups"])
    md = (a / "evaluation-results.md").read_text()
    man = json.loads((a / "analysis_manifest.json").read_text())
    assert "SIMULATED" in md and "test-limited" in md and man["inputs"] and man["outputs"]
    assert "analysis manifest `sha256:" in md


def test_KG_19_held_out_campaigns_are_refused_from_an_agent_session_and_when_incomplete(tmp_path: Path) -> None:
    root = _camp(tmp_path, n_scenarios=4, repeats=1)
    meta = json.loads((root / "campaign.json").read_text())
    (root / "campaign.json").write_text(json.dumps({**meta, "split": "eval"}))
    for man in root.glob("shards/*/units/*/manifest.json"):  # simulated: I9 observed live (KG-15 #193 backstop)
        m = json.loads(man.read_text())
        m["supervisor"]["i9_observed"] = "live"
        man.write_text(json.dumps(m))
    c = load_campaign(root)
    with pytest.raises(Refused, match="AI-agent session"):
        guard(c, {"CLAUDECODE": "1"})
    guard(c, {})  # operator terminal, complete campaign: allowed
    c.units.pop()
    with pytest.raises(Refused, match="incomplete"):
        guard(c, {})
