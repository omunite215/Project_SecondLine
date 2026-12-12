"""Scenario-cluster bootstrap (plan S4).

Resample *scenarios* with replacement (whole clusters: every arm, repeat and break of a drawn scenario comes along),
B = 10,000 by default, 95% percentile intervals, a fixed seed recorded in the analysis manifest.

One `ClusterBootstrap` per analysis: its resample matrix is drawn once from numpy `Generator(PCG64(seed))` and cached,
so every statistic, and both arms of every paired comparison, use identical resamples. A resample is represented as
per-scenario multiplicities (a B x S count matrix), so a ratio-of-sums rate on a resample is
`(C @ num_s) / (C @ den_s)`: the same pooled estimator as the point estimate, applied to the resampled clusters.

Percentiles use numpy's default linear interpolation (Hyndman-Fan type 7). BCa (`bca_interval`) is a sensitivity only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from numpy.typing import NDArray
from scipy import stats as sps

DEFAULT_B = 10_000
DEFAULT_SEED = 20261211  # written to analysis_manifest.json; the frozen value is whatever KG-16 pins


@dataclass(frozen=True)
class Interval:
    estimate: float | None
    low: float | None
    high: float | None
    dropped: int = 0  # resamples where the statistic was undefined (zero denominator), counted, never imputed
    b: int = 0

    @property
    def half_width(self) -> float | None:
        return None if self.low is None or self.high is None else (self.high - self.low) / 2

    def excludes_zero(self) -> bool:
        return self.low is not None and self.high is not None and (self.low > 0 or self.high < 0)

    def as_json(self) -> dict[str, float | int | None]:
        def r(x: float | None) -> float | None:  # presentation rounding, once
            return None if x is None else round(x, 6)

        return {
            "estimate": r(self.estimate),
            "low": r(self.low),
            "high": r(self.high),
            "dropped": self.dropped,
            "b": self.b,
        }


class ClusterBootstrap:
    def __init__(self, scenarios: Sequence[str], b: int = DEFAULT_B, seed: int = DEFAULT_SEED) -> None:
        if not scenarios:
            raise ValueError("no scenarios to resample")
        self.scenarios = sorted(set(scenarios))
        self.index = {s: i for i, s in enumerate(self.scenarios)}
        self.b = b
        self.seed = seed
        rng = np.random.Generator(np.random.PCG64(seed))
        s = len(self.scenarios)
        draws = rng.integers(0, s, size=(b, s))
        counts = np.zeros((b, s), dtype=np.int64)
        np.add.at(counts, (np.repeat(np.arange(b), s), draws.ravel()), 1)
        self.counts: NDArray[np.int64] = counts  # B x S multiplicities

    def vector(self, per_scenario: Mapping[str, int | float]) -> NDArray[np.float64]:
        v = np.zeros(len(self.scenarios), dtype=np.float64)
        for s, x in per_scenario.items():
            v[self.index[s]] = float(x)
        return v

    def ratio(self, num: Mapping[str, int], den: Mapping[str, int]) -> NDArray[np.float64]:
        """Resampled ratio-of-sums; NaN where the resampled denominator is 0."""
        n = self.counts @ self.vector(num)
        d = self.counts @ self.vector(den)
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(d > 0, n / np.where(d > 0, d, 1), np.nan)

    def interval(self, estimate: float | None, draws: NDArray[np.float64], level: float = 0.95) -> Interval:
        ok = draws[~np.isnan(draws)]
        dropped = int(draws.size - ok.size)
        if ok.size == 0 or estimate is None:
            return Interval(estimate, None, None, dropped, self.b)
        a = (1 - level) / 2
        lo, hi = np.percentile(ok, [100 * a, 100 * (1 - a)])
        return Interval(estimate, float(lo), float(hi), dropped, self.b)

    def statistic(self, fn: Callable[[NDArray[np.int64]], float | None]) -> NDArray[np.float64]:
        """Any statistic of the multiplicity vector (used for pooled quantiles and pass^k)."""
        out = np.empty(self.b, dtype=np.float64)
        for i in range(self.b):
            v = fn(self.counts[i])
            out[i] = np.nan if v is None else v
        return out


def frac(x: Fraction | None) -> float | None:
    return None if x is None else float(x)


def bca_interval(
    estimate: float, draws: NDArray[np.float64], jackknife: NDArray[np.float64], level: float = 0.95
) -> tuple[float, float] | None:
    """Bias-corrected and accelerated interval (Efron 1987) from bootstrap draws and leave-one-cluster-out jackknife
    values. Sensitivity only (Q2); the registered interval is the percentile one."""
    ok = draws[~np.isnan(draws)]
    jk = jackknife[~np.isnan(jackknife)]
    if ok.size == 0 or jk.size < 3:
        return None
    p = (np.sum(ok < estimate) + 0.5 * np.sum(ok == estimate)) / ok.size
    if p <= 0 or p >= 1:
        return None
    z0 = sps.norm.ppf(p)
    d = jk.mean() - jk
    den = 6 * (np.sum(d**2) ** 1.5)
    acc = 0.0 if den == 0 else float(np.sum(d**3) / den)
    out = []
    for a in ((1 - level) / 2, 1 - (1 - level) / 2):
        z = sps.norm.ppf(a)
        adj = sps.norm.cdf(z0 + (z0 + z) / (1 - acc * (z0 + z)))
        out.append(float(np.percentile(ok, 100 * adj)))
    return out[0], out[1]


def nearest_rank_quantile(values: NDArray[np.float64], weights: NDArray[np.int64] | None, q: float) -> float | None:
    """Exact pooled quantile (decision (h)): the nearest-rank order statistic, value at rank ceil(q * N) of the sorted
    pooled samples. `values` must be sorted ascending; `weights` are integer multiplicities (bootstrap), or None."""
    if values.size == 0:
        return None
    if weights is None:
        n = values.size
        rank = max(1, int(np.ceil(q * n)))
        return float(values[rank - 1])
    total = int(weights.sum())
    if total == 0:
        return None
    rank = max(1, int(np.ceil(q * total)))
    cum = np.cumsum(weights)
    return float(values[int(np.searchsorted(cum, rank))])
