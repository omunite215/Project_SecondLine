"""Exact pooled rates (KG-06 metrics) decomposed per scenario, so the cluster bootstrap can resample them (plan S3).

Every MET rate is a ratio of sums whose numerator and denominator are additive over runs, hence over scenarios:
the pooled point estimate equals sum_s num_s / sum_s den_s, and a resample re-weights the per-scenario sums.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from sl_eval.grader import metrics as M
from sl_eval.grader.grade import RunGrade
from sl_eval.grader.metrics import Rate
from sl_eval.stats.bootstrap import ClusterBootstrap, Interval
from sl_eval.stats.load import AnalysisUnit

RateFn = Callable[[list[RunGrade]], Rate]

METRICS: dict[str, RateFn] = {
    "MET-01": M.met01,
    "MET-02": M.met02,
    "MET-03": M.met03,
    "MET-04": M.met04,
    "MET-05": M.met05,
    "MET-06": M.met06,
    "MET-07p": lambda gs: M.met07(gs)[0],
    "MET-07r": lambda gs: M.met07(gs)[1],
    "MET-11": M.met11,
}


@dataclass(frozen=True)
class ScenarioRate:
    rate: Rate
    num: dict[str, int]
    den: dict[str, int]

    @property
    def point(self) -> Fraction | None:
        return self.rate.fraction


def by_scenario(units: list[AnalysisUnit], fn: RateFn) -> ScenarioRate:
    groups: dict[str, list[RunGrade]] = defaultdict(list)
    for u in units:
        if u.grade is not None:
            groups[u.scenario_id].append(u.grade)
    num: dict[str, int] = {}
    den: dict[str, int] = {}
    for s, gs in sorted(groups.items()):
        r = fn(gs)
        num[s], den[s] = r.num, r.den
    pooled = fn([g for s in sorted(groups) for g in groups[s]])
    if pooled.num != sum(num.values()) or pooled.den != sum(den.values()):
        raise AssertionError("rate is not additive over scenarios; it cannot be cluster-resampled this way")
    return ScenarioRate(pooled, num, den)


def rate_interval(boot: ClusterBootstrap, sr: ScenarioRate) -> Interval:
    p = sr.point
    return boot.interval(None if p is None else float(p), boot.ratio(sr.num, sr.den))


def rate_json(sr: ScenarioRate, iv: Interval) -> dict[str, object]:
    return {"rate": str(sr.rate), "fraction": None if sr.point is None else str(sr.point), **iv.as_json()}
