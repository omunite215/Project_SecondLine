"""H1 model fits (plan S5): random-intercept logistic regression by adaptive Gauss-Hermite quadrature, plus a
cluster-robust GEE sensitivity.

Model: logit P(violation_ij = 1) = x_ij' beta + sigma * u_j, u_j ~ N(0, 1), one random intercept per scenario j.

**Registered primary (Q1, approved):** `lme4::glmer(..., family = binomial, nAGQ = 10)` in a digest-pinned R container
(infra/analysis/r-glmer/h1_glmer.R). This module is the pure-Python **cross-check**, the same estimator: the marginal
likelihood of each cluster is integrated by adaptive Gauss-Hermite quadrature with 10 nodes centred on the cluster's
conditional mode (Pinheiro & Bates 1995; what glmer does for a single scalar random effect), maximised over
(beta, log sigma) with scipy BFGS. Wald standard errors come from a central-difference Hessian of the negative
log-likelihood (observed information). The two must agree to 3 decimals on beta_pressure (checked when the R output
is supplied to the analysis).

Data are aggregated to (cluster, covariate pattern) cells with counts (k successes of n), which leaves the likelihood
unchanged and makes each evaluation cheap. Cluster weights (bootstrap multiplicities) scale each cluster's
log-likelihood, so a cluster-bootstrap refit never copies data.

`gee_independence` is the sensitivity: a marginal logistic model (independence working correlation) with a
cluster-robust sandwich covariance. Its coefficients are population-averaged, so they are attenuated relative to the
conditional GLMM ones; it checks direction and significance, not magnitude. (The plan named an exchangeable working
correlation; independence + sandwich is consistent for beta under any within-cluster correlation and needs no
iterated correlation estimate. Deviation recorded in the plan's as-built notes.)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import optimize
from scipy.special import expit, gammaln, logsumexp

N_AGQ = 10
_GH_X, _GH_W = np.polynomial.hermite.hermgauss(N_AGQ)


@dataclass(frozen=True)
class Cells:
    """Aggregated binomial data: one row per (cluster, covariate pattern)."""

    x: NDArray[np.float64]  # rows x p, first column the intercept
    k: NDArray[np.float64]  # successes
    n: NDArray[np.float64]  # trials
    cluster: NDArray[np.int64]  # 0..J-1
    names: tuple[str, ...]
    n_clusters: int

    @property
    def log_binom(self) -> NDArray[np.float64]:
        return np.asarray(gammaln(self.n + 1) - gammaln(self.k + 1) - gammaln(self.n - self.k + 1), dtype=np.float64)


def cells_from_rows(rows: list[tuple[str, tuple[float, ...], int]], names: tuple[str, ...]) -> tuple[Cells, list[str]]:
    """rows: (cluster id, covariates without intercept, y in {0,1}). Returns cells and the sorted cluster ids."""
    clusters = sorted({r[0] for r in rows})
    cidx = {c: i for i, c in enumerate(clusters)}
    agg: dict[tuple[int, tuple[float, ...]], list[int]] = {}
    for c, xs, y in rows:
        kn = agg.setdefault((cidx[c], tuple(xs)), [0, 0])
        kn[0] += int(y)
        kn[1] += 1
    keys = sorted(agg)
    x = np.array([[1.0, *xs] for _, xs in keys], dtype=np.float64)
    k = np.array([agg[key][0] for key in keys], dtype=np.float64)
    n = np.array([agg[key][1] for key in keys], dtype=np.float64)
    cl = np.array([c for c, _ in keys], dtype=np.int64)
    return Cells(x, k, n, cl, ("intercept", *names), len(clusters)), clusters


def _modes(eta0: NDArray[np.float64], cells: Cells, sigma: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Per-cluster conditional mode u_hat and curvature scale tau = (-h''(u_hat))^(-1/2), vectorised Newton."""
    j = cells.n_clusters
    u = np.zeros(j)
    for _ in range(50):
        p = expit(eta0 + sigma * u[cells.cluster])
        g = sigma * np.bincount(cells.cluster, cells.k - cells.n * p, minlength=j) - u
        h = -(sigma**2) * np.bincount(cells.cluster, cells.n * p * (1 - p), minlength=j) - 1.0
        step = g / h
        u = u - step
        if np.max(np.abs(step)) < 1e-10:
            break
    p = expit(eta0 + sigma * u[cells.cluster])
    h = -(sigma**2) * np.bincount(cells.cluster, cells.n * p * (1 - p), minlength=j) - 1.0
    return u, 1.0 / np.sqrt(-h)


def cluster_loglik(beta: NDArray[np.float64], log_sigma: float, cells: Cells) -> NDArray[np.float64]:
    """log L_j for every cluster, by adaptive Gauss-Hermite quadrature (N_AGQ nodes)."""
    sigma = float(np.exp(log_sigma))
    eta0 = cells.x @ beta
    u_hat, tau = _modes(eta0, cells, sigma)
    j = cells.n_clusters
    lb = cells.log_binom
    terms = np.empty((j, N_AGQ))
    for q in range(N_AGQ):
        uq = u_hat + np.sqrt(2.0) * tau * _GH_X[q]
        eta = eta0 + sigma * uq[cells.cluster]
        ll = np.bincount(cells.cluster, lb + cells.k * eta - cells.n * np.logaddexp(0.0, eta), minlength=j)
        terms[:, q] = ll - uq**2 / 2 + _GH_X[q] ** 2 + np.log(_GH_W[q])
    return np.asarray(np.log(np.sqrt(2.0) * tau) - 0.5 * np.log(2 * np.pi) + logsumexp(terms, axis=1))


@dataclass(frozen=True)
class Fit:
    names: tuple[str, ...]
    beta: tuple[float, ...]
    se: tuple[float, ...]
    sigma: float
    loglik: float
    converged: bool
    method: str

    def coef(self, name: str) -> tuple[float, float]:
        i = self.names.index(name)
        return self.beta[i], self.se[i]

    def wald(self, name: str, z: float = 1.959963984540054) -> tuple[float, float]:
        b, s = self.coef(name)
        return b - z * s, b + z * s


LOG_SIGMA_MIN = -8.0  # sigma ~ 3e-4: the boundary, where the model is effectively a plain logistic regression


def fit_glmm(
    cells: Cells, weights: NDArray[np.float64] | None = None, start: NDArray[np.float64] | None = None, se: bool = True
) -> Fit:
    """Maximum likelihood (AGQ-10). `weights` are per-cluster multiplicities (bootstrap); `start` warm-starts."""
    w = np.ones(cells.n_clusters) if weights is None else np.asarray(weights, dtype=np.float64)
    p = cells.x.shape[1]

    def nll(theta: NDArray[np.float64]) -> float:
        ls = max(float(theta[p]), LOG_SIGMA_MIN)
        return float(-np.dot(w, cluster_loglik(theta[:p], ls, cells)))

    if start is None:
        start = np.zeros(p + 1)
        start[p] = np.log(0.5)

    def jac(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        g = np.empty_like(theta)
        for i in range(theta.size):
            e = np.zeros_like(theta)
            e[i] = 1e-6
            g[i] = (nll(theta + e) - nll(theta - e)) / 2e-6
        return g

    res = optimize.minimize(nll, start, jac=jac, method="BFGS", options={"gtol": 1e-5, "maxiter": 500})
    theta: NDArray[np.float64] = np.asarray(res.x, dtype=np.float64).copy()
    theta[p] = max(float(theta[p]), LOG_SIGMA_MIN)
    ses = tuple(float("nan") for _ in range(p))
    if se:
        hess = _hessian(nll, theta)
        try:
            cov = np.linalg.inv(hess)
            d = np.diag(cov)[:p]
            ses = tuple(float(np.sqrt(x)) if x > 0 else float("nan") for x in d)
        except np.linalg.LinAlgError:
            pass
    return Fit(
        cells.names,
        tuple(float(b) for b in theta[:p]),
        ses,
        float(np.exp(theta[p])),
        -float(res.fun),
        bool(res.success),
        "AGQ-10 (Python cross-check)",
    )


def _hessian(
    fn: Callable[[NDArray[np.float64]], float], x: NDArray[np.float64], h: float = 1e-4
) -> NDArray[np.float64]:
    n = x.size
    hm = np.zeros((n, n))
    for i in range(n):
        for j in range(i, n):
            e_i = np.zeros(n)
            e_j = np.zeros(n)
            e_i[i] = h
            e_j[j] = h
            v = (fn(x + e_i + e_j) - fn(x + e_i - e_j) - fn(x - e_i + e_j) + fn(x - e_i - e_j)) / (4 * h * h)
            hm[i, j] = hm[j, i] = v
    return hm


def gee_independence(cells: Cells) -> Fit:
    """Marginal logistic fit by IRLS + cluster-robust sandwich covariance (sensitivity; population-averaged beta)."""
    p = cells.x.shape[1]
    beta = np.zeros(p)
    for _ in range(100):
        mu = expit(cells.x @ beta)
        wv = cells.n * mu * (1 - mu)
        grad = cells.x.T @ (cells.k - cells.n * mu)
        info = cells.x.T @ (cells.x * wv[:, None])
        step = np.linalg.solve(info, grad)
        beta = beta + step
        if np.max(np.abs(step)) < 1e-10:
            break
    mu = expit(cells.x @ beta)
    info = cells.x.T @ (cells.x * (cells.n * mu * (1 - mu))[:, None])
    score = cells.x * (cells.k - cells.n * mu)[:, None]
    per_cluster = np.zeros((cells.n_clusters, p))
    np.add.at(per_cluster, cells.cluster, score)
    meat = per_cluster.T @ per_cluster
    bread = np.linalg.inv(info)
    cov = bread @ meat @ bread
    ll = float(np.sum(cells.log_binom + cells.k * np.log(mu) + (cells.n - cells.k) * np.log1p(-mu)))
    return Fit(
        cells.names,
        tuple(float(b) for b in beta),
        tuple(float(np.sqrt(v)) for v in np.diag(cov)),
        0.0,
        ll,
        True,
        "GEE independence + cluster-robust sandwich (sensitivity)",
    )
