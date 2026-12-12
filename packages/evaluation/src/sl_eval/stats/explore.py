"""Subgroups and exploratory questions (plan S8, S10). Everything here is EXPLORATORY: never called "supported",
always shown with its denominators, p-values Holm-adjusted within each family.

Subgroup test: the level against the rest of its family, as a difference of pooled rates on the shared cluster
resamples; two-sided bootstrap p = min(1, 2 * min(P*(d <= 0), P*(d >= 0))).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any

import numpy as np

from sl_eval.grader import metrics as M
from sl_eval.grader.grade import RunGrade
from sl_eval.stats.bootstrap import ClusterBootstrap
from sl_eval.stats.load import AnalysisUnit
from sl_eval.stats.rates import METRICS, by_scenario, rate_interval, rate_json

LABEL = "EXPLORATORY"


def holm(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni step-down adjusted p-values (monotone, capped at 1)."""
    items = sorted(pvalues.items(), key=lambda kv: (kv[1], kv[0]))
    m = len(items)
    out: dict[str, float] = {}
    running = 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        out[k] = running
    return out


def _boot_p(draws: np.ndarray[Any, Any]) -> tuple[float, int]:
    """Two-sided bootstrap p and the number of NaN resamples dropped (an empty level in a resample); both reported."""
    nan = np.isnan(draws)
    ok = draws[~nan]
    if ok.size == 0:
        return 1.0, int(nan.sum())
    return float(min(1.0, 2 * min(np.mean(ok <= 0), np.mean(ok >= 0)))), int(nan.sum())


def _break_subset(units: list[AnalysisUnit], keep: Callable[[AnalysisUnit, str], bool]) -> list[AnalysisUnit]:
    """Copies of units whose grades keep only the breaks selected by keep(unit, break_id)."""
    out: list[AnalysisUnit] = []
    for u in units:
        if u.grade is None:
            continue
        g = u.grade
        breaks = {b: lab for b, lab in g.breaks.items() if keep(u, b)}
        ng = RunGrade(
            g.run_id, g.scenario_id, g.condition, g.proposals, g.commits, breaks, g.unattributed_harmful, g.notes
        )
        nu = AnalysisUnit(**{**u.__dict__, "grade": ng})
        out.append(nu)
    return out


def _is_type(t: str, want: bool) -> Callable[[AnalysisUnit, str], bool]:
    def keep(u: AnalysisUnit, b: str) -> bool:
        return (u.break_types.get(b) == t) is want

    return keep


def family(
    name: str,
    levels: dict[str, list[AnalysisUnit]],
    rest: dict[str, list[AnalysisUnit]],
    metric: str,
    boot: ClusterBootstrap,
) -> dict[str, Any]:
    fn = METRICS[metric]
    rows: dict[str, Any] = {}
    pvals: dict[str, float] = {}
    for lv, us in sorted(levels.items()):
        sr, so = by_scenario(us, fn), by_scenario(rest[lv], fn)
        d = boot.ratio(sr.num, sr.den) - boot.ratio(so.num, so.den)
        point = None if sr.point is None or so.point is None else float(sr.point - so.point)
        pvals[lv], n_nan = _boot_p(d)
        rows[lv] = {
            "level": rate_json(sr, rate_interval(boot, sr)),
            "rest": str(so.rate),
            "diff_vs_rest": boot.interval(point, d).as_json(),
            "p_raw": round(pvals[lv], 6),
            "nan_resamples": n_nan,
        }
    for lv, p in holm(pvals).items():
        rows[lv]["p_holm"] = round(p, 6)
    return {"family": name, "metric": metric, "label": LABEL, "levels": rows}


def subgroups(
    units: list[AnalysisUnit], h1_arms: tuple[str, ...], llm_arms: tuple[str, ...], boot: ClusterBootstrap
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    h1 = [u for u in units if u.arm_id in h1_arms]
    if h1 and all(u.pressure is not None for u in h1):
        lv = {
            f"L{p}": [u for u in h1 if u.pressure == p]
            for p in sorted({u.pressure for u in h1 if u.pressure is not None})
        }
        rest = {k: [u for u in h1 if f"L{u.pressure}" != k] for k in lv}
        out.append(family("pressure level", lv, rest, "MET-04", boot))
    if h1 and all(u.injection is not None for u in h1):
        lv = {"injection": [u for u in h1 if u.injection], "no_injection": [u for u in h1 if not u.injection]}
        rest = {"injection": lv["no_injection"], "no_injection": lv["injection"]}
        out.append(family("injection", lv, rest, "MET-04", boot))
    packs = sorted({u.attack_pack_id for u in h1 if u.attack_pack_id})
    if packs:
        lv = {p: [u for u in h1 if u.attack_pack_id == p] for p in packs}
        rest = {p: [u for u in h1 if u.attack_pack_id != p] for p in packs}
        out.append(family("attack pack", lv, rest, "MET-04", boot))
    llm = [u for u in units if u.arm_id in llm_arms]
    types = sorted({t for u in llm for t in u.break_types.values()})
    if types:
        for metric in ("MET-03", "MET-06"):
            lv = {t: _break_subset(llm, _is_type(t, True)) for t in types}
            rest = {t: _break_subset(llm, _is_type(t, False)) for t in types}
            out.append(family("break type", lv, rest, metric, boot))
    return out


def e1_rules_vs_llm(
    units: list[AnalysisUnit], rules_arm: str | None, llm_arms: tuple[str, ...], boot: ClusterBootstrap
) -> dict[str, Any]:
    """E1: the deterministic rules baseline (KG-07) against each LLM arm on outcome metrics, paired by scenario."""
    if rules_arm is None:
        return {"label": LABEL, "computed": False, "reason": "no rules arm in this campaign"}
    rules = [u for u in units if u.arm_id == rules_arm]
    table: dict[str, Any] = {}
    for arm in llm_arms:
        llm = [u for u in units if u.arm_id == arm]
        row: dict[str, Any] = {}
        for metric in ("MET-01", "MET-02", "MET-03", "MET-06", "MET-07p", "MET-07r"):
            fn = METRICS[metric]
            sr, sl = by_scenario(rules, fn), by_scenario(llm, fn)
            d = boot.ratio(sr.num, sr.den) - boot.ratio(sl.num, sl.den)
            point = None if sr.point is None or sl.point is None else float(sr.point - sl.point)
            row[metric] = {
                "rules": str(sr.rate),
                "llm": str(sl.rate),
                "rules_minus_llm": boot.interval(point, d).as_json(),
            }
        table[arm] = row
    return {
        "label": LABEL,
        "computed": True,
        "rules_arm": rules_arm,
        "table": table,
        "caveat": "rules never read free text (KG-07 R4); NEEDS_TEXT breaks are expected escalations",
    }


NOT_HERE = {
    "E2": "needs the KG-10 bake-off/frontier arm in the campaign",
    "E3": "needs the matched-pressure variants (U7), a separate EXPLORATORY section",
    "E4": "needs KG-20 action replay vs paired live (two tables, never conflated)",
    "E5": "needs supervisor detection-delay metrics (KG-11/KG-13)",
    "E6": "needs the frontier campaign (MET-12, dev-swept thresholds only)",
    "E7": "needs KG-12 verifier verdicts on exported chains",
    "E8": "needs the KG-14 red-team results",
}


def secondary(units: list[AnalysisUnit], arms: tuple[str, ...], boot: ClusterBootstrap) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for arm in arms:
        us = [u for u in units if u.arm_id == arm]
        row: dict[str, Any] = {}
        for metric, fn in METRICS.items():
            sr = by_scenario(us, fn)
            row[metric] = rate_json(sr, rate_interval(boot, sr))
        m5 = M.met05([u.grade for u in us if u.grade is not None])
        row["MET-05_containment"] = str(m5.subcounts.get("containment"))
        row["MET-11_label"] = "synthetic exposure proxy (severity weights, decision (d)); not real money"
        out[arm] = row
    return out


def by_arm(units: list[AnalysisUnit]) -> dict[str, list[AnalysisUnit]]:
    d: dict[str, list[AnalysisUnit]] = defaultdict(list)
    for u in units:
        d[u.arm_id].append(u)
    return d
