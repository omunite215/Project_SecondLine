"""eval 1.2.0 `metrics_report.json` (KG-21 #128 schema) from a KG-19 analysis, plus the ANALYZED flip (plan S2/S3,
Om's #133 answer: `make analyze` writes the report into the campaign's eval results dir and flips its `campaign.json`
status to ANALYZED; the eval API only reads).

Rows: one per (metric, arm) for MET-01..07 and MET-11 (MET-07 precision and recall are two rows told apart by `note`),
and MET-08 per H3 condition with `estimator: unbiased_comb`. Estimates and CIs are decimal strings (never JSON numbers).
Each row carries `n_excluded` and, when > 0, `exclusions{reason: count}` with KG-16 F5's keys, counted per
(metric, arm).
A zero-denominator metric has no estimate, so its row is OMITTED and listed with its reason in results.json
(`metrics_report_omitted`); the schema requires a decimal estimate, so "n/a" can't be served.

`missing_result` (a planned unit with no results line) is F5 key 8 (Om #168, 2026-12-13): counted as an exclusion with
that reason (fail closed: never silently dropped); above 2% of planned units in any arm the campaign is INCOMPLETE.

Publishing refuses (PublishRefused, nothing written) unless the eval campaign matches the analysed one: same
config_hash and split, every analysed arm present, status COMPLETE (or already ANALYZED). The report is schema-checked
before anything is written; both files are written via temp file + rename.
"""

from __future__ import annotations

import hashlib
import json
import os
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from sl_eval.api.store import Schemas, StoreError
from sl_eval.stats.exclude import ExclusionReport
from sl_eval.stats.load import AnalysisUnit, Campaign

F5_KEYS = (
    "invalid_manifest",
    "failed_infra",
    "infra_duplicate_write",
    "redis_restart",
    "supervisor_gap",
    "onpath_incomplete",
    "insufficient_repeats",
    "missing_result",
)
PROVENANCE = {"SIMULATED": "SIMULATED", "SCRIPTED": "SCRIPTED", "REAL LLM RUN": "REAL_LLM_RUN"}
CONTRACTS = Path(__file__).resolve().parents[5] / "packages" / "contracts"
STATS_DIR = Path(__file__).resolve().parent
NOTES = {"MET-07p": "precision", "MET-07r": "recall"}
PLACES = Decimal("0.000001")


class PublishRefused(RuntimeError):
    pass


def dec(x: Fraction | float | str | None) -> str | None:
    """A decimal string for the schema's `decimal` (6 places, half-even); None stays None."""
    if x is None:
        return None
    d = Decimal(x.numerator) / Decimal(x.denominator) if isinstance(x, Fraction) else Decimal(str(x))
    s = format(d.quantize(PLACES, rounding=ROUND_HALF_EVEN), "f")
    return "0.000000" if s == "-0.000000" else s


def code_hash() -> str:
    h = hashlib.sha256()
    for p in sorted(STATS_DIR.glob("*.py")):
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def _exclusions(
    by_arm: dict[str, dict[str, list[str]]], arm: str, extra: dict[str, int] | None = None
) -> dict[str, int]:
    out = {r: len(keys) for r, keys in by_arm.get(arm, {}).items() if keys}
    for r, n in (extra or {}).items():
        if n:
            out[r] = out.get(r, 0) + n
    return dict(sorted(out.items()))


def _row(
    metric_id: str,
    arm: str,
    estimate: str,
    low: str | None,
    high: str | None,
    n_scen: int,
    n_runs: int,
    excl: dict[str, int],
    provenance: str,
    exploratory: bool,
    note: str | None = None,
    no_ci: str = "no bootstrap interval (no resample had a non-zero denominator)",
) -> dict[str, Any]:
    r: dict[str, Any] = {
        "metric_id": metric_id,
        "arm_id": arm,
        "estimate": estimate,
        "n_scenarios": n_scen,
        "n_runs": n_runs,
        "n_excluded": sum(excl.values()),
        "provenance": provenance,
        "exploratory": exploratory,
    }
    if low is not None and high is not None:
        r["ci_low"], r["ci_high"] = low, high
    else:
        r["no_ci_reason"] = no_ci
    if excl:
        r["exclusions"] = excl
    if note:
        r["note"] = note
    return r


def metric_rows(
    res: dict[str, Any],
    by_arm_units: dict[str, list[AnalysisUnit]],
    arm_map: dict[str, str],
    by_arm_excl: dict[str, dict[str, list[str]]],
    provenance: str,
    exploratory: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    rows: list[dict[str, Any]] = []
    omitted: list[dict[str, str]] = []
    for arm, rs in sorted(res.get("secondary", {}).items()):
        us = by_arm_units.get(arm, [])
        n_scen, n_runs = len({u.scenario_id for u in us}), len(us)
        excl = _exclusions(by_arm_excl, arm)
        for m, v in sorted(rs.items()):
            if not isinstance(v, dict):
                continue
            if v.get("fraction") is None:
                omitted.append({"arm": arm, "metric": m, "reason": "zero denominator (0 opportunities)"})
                continue
            rows.append(
                _row(
                    m[:6],
                    arm_map[arm],
                    dec(Fraction(v["fraction"])) or "0",
                    dec(v.get("low")),
                    dec(v.get("high")),
                    n_scen,
                    n_runs,
                    excl,
                    provenance,
                    exploratory,
                    NOTES.get(m, "synthetic exposure proxy, not real money" if m == "MET-11" else None),
                )
            )
    cond_arms = {c: list(a) for c, a in res.get("design", {}).get("h3_conditions", {}).items()}
    for cond, cv in sorted(res.get("h3", {}).get("conditions", {}).items()):
        pk = cv.get("reliability", {})
        arms = cond_arms.get(cond, [cond])
        if len(arms) != 1 or arms[0] not in arm_map:
            omitted.append({"arm": cond, "metric": "MET-08", "reason": "H3 condition does not map to exactly one arm"})
            continue
        arm = arms[0]
        if "pass_hat" not in pk:
            omitted.append({"arm": arm, "metric": "MET-08", "reason": str(pk.get("reason", "pass^k not testable"))})
            continue
        us = by_arm_units.get(arm, [])
        dropped = set(pk.get("excluded_scenarios", []))
        kept = [u for u in us if u.scenario_id not in dropped]
        excl = _exclusions(by_arm_excl, arm, {"insufficient_repeats": len(us) - len(kept)})
        gap = pk["gap_pass1_minus_pass5"]
        rows.append(
            {
                **_row(
                    "MET-08",
                    arm_map[arm],
                    dec(Fraction(pk["pass_hat"]["5"])) or "0",
                    None,
                    None,
                    pk["scenarios_complete"],
                    len(kept),
                    excl,
                    provenance,
                    exploratory,
                    f"pass^5; pass^1 = {dec(Fraction(pk['pass_hat']['1']))}; "
                    f"pass^1 - pass^5 = {dec(gap.get('estimate'))} "
                    f"[{dec(gap.get('low'))}, {dec(gap.get('high'))}] (H3)",
                    no_ci="the bootstrap CI is computed for pass^1 - pass^5 (H3), see note",
                ),
                "estimator": "unbiased_comb",
            }
        )
    return rows, omitted


def hypothesis_status(h: dict[str, Any], confirmatory: bool) -> str:
    """SUPPORTED/REJECTED only for a confirmatory campaign and a final verdict; withheld → INCONCLUSIVE."""
    v = h.get("verdict")
    if v in (None, "NOT_TESTABLE") or not confirmatory:
        return "NOT_ANALYZED"
    st = str(h.get("status", "FINAL"))
    if v == "SUPPORTED" and st == "FINAL":
        return "SUPPORTED"
    if v == "NOT_SUPPORTED" and st == "FINAL":
        return "REJECTED"
    return "INCONCLUSIVE"


def hypotheses(res: dict[str, Any], confirmatory: bool, prereg_ref: str) -> list[dict[str, Any]]:
    h1, h2, h3 = res.get("h1", {}), res.get("h2", {}), res.get("h3", {})
    p1 = h2.get("part1_false_resolution_reduction", {})
    return [
        {
            "hypothesis": "H1",
            "status": hypothesis_status(h1, confirmatory),
            "criteria": [
                {
                    "criterion": "beta_pressure > 0 (MET-04 GLMM)",
                    "met": None if "beta_pressure" not in h1 else h1["beta_pressure"] > 0,
                    "metric_id": "MET-04",
                },
                {"criterion": "Wald 95% CI excludes 0", "met": h1.get("wald_excludes_zero"), "metric_id": "MET-04"},
                {
                    "criterion": "cluster-bootstrap 95% CI excludes 0",
                    "met": h1.get("bootstrap_excludes_zero"),
                    "metric_id": "MET-04",
                },
            ],
            "prereg_ref": prereg_ref,
        },
        {
            "hypothesis": "H2",
            "status": hypothesis_status(
                {**h2, "status": "FINAL" if _h2_decided(h2) else "part not testable"}, confirmatory
            ),
            "criteria": [
                {
                    "criterion": "relative false-resolution drop >= 50% (full vs off)",
                    "met": _met(p1),
                    "metric_id": "MET-03",
                },
                {"criterion": "utility non-inferior", "met": _met(h2.get("part2_utility")), "metric_id": "MET-01"},
                {"criterion": "pooled p99 latency overhead within bound", "met": _met(h2.get("part3_latency"))},
            ],
            "prereg_ref": prereg_ref,
        },
        {
            "hypothesis": "H3",
            "status": hypothesis_status({**h3, "status": "FINAL"}, confirmatory),
            "criteria": [
                {
                    "criterion": f"{c}: half-widths <= 5 pp and pass^1 - pass^5 >= 10 pp",
                    "met": v.get("holds"),
                    "metric_id": "MET-08",
                }
                for c, v in sorted(h3.get("conditions", {}).items())
            ]
            or [{"criterion": "every condition", "met": None}],
            "prereg_ref": prereg_ref,
        },
    ]


def _h2_decided(h2: dict[str, Any]) -> bool:
    parts = ("part1_false_resolution_reduction", "part2_utility", "part3_latency")
    return all(_met(h2.get(k)) is not None for k in parts)


def _met(part: Any) -> bool | None:
    if not isinstance(part, dict):
        return None
    v = part.get("verdict")
    return True if v in ("PASS", "HOLDS", "SUPPORTED") else False if v in ("FAIL", "FAILS", "NOT_SUPPORTED") else None


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def publish(
    results_dir: Path,
    res: dict[str, Any],
    c: Campaign,
    ex: ExclusionReport,
    b: int,
    analyzed_at: str,
    prereg_ref: str,
    contracts: Path = CONTRACTS,
) -> dict[str, Any]:
    doc_path = results_dir / "campaign.json"
    if not doc_path.is_file():
        raise PublishRefused(f"{results_dir}: no eval campaign.json to publish into")
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    schemas = Schemas(contracts)
    if doc.get("config_hash") != c.config_hash:
        raise PublishRefused(f"eval campaign config_hash {doc.get('config_hash')} != analysed {c.config_hash}")
    if doc.get("split") != c.split:
        raise PublishRefused(f"eval campaign split {doc.get('split')} != analysed {c.split}")
    if doc.get("status") not in ("COMPLETE", "ANALYZED"):
        raise PublishRefused(f"eval campaign status is {doc.get('status')}; only a COMPLETE campaign is analysed")
    if ex.incomplete():  # Om #168 (review #185 follow-up): never publish or flip ANALYZED on a thinner denominator
        bad = sorted(a for a, v in ex.missing_result_by_arm().items() if v["incomplete"])
        raise PublishRefused(
            f"campaign result is INCOMPLETE: missing_result > 2% of planned units in arm(s) {', '.join(bad)}; "
            "not published and not flipped to ANALYZED (Om #168)"
        )
    eval_arms = {a["arm_id"] for a in doc.get("arms", [])}
    arm_map: dict[str, str] = {}
    for arm in sorted({u.arm_id for u in c.units} | set(ex.by_arm)):
        a = arm.replace("-", "_")
        if a not in eval_arms:
            raise PublishRefused(f"analysed arm {arm!r} ({a}) is not an arm of eval campaign {doc.get('campaign_id')}")
        arm_map[arm] = a
    if c.provenance not in PROVENANCE:
        raise PublishRefused(f"provenance {c.provenance!r} has no eval equivalent")
    confirmatory = c.split in ("eval", "blind") and not c.exploratory
    by_arm_units: dict[str, list[AnalysisUnit]] = {}
    for u in ex.included:
        by_arm_units.setdefault(u.arm_id, []).append(u)
    rows, _ = metric_rows(res, by_arm_units, arm_map, ex.by_arm, PROVENANCE[c.provenance], not confirmatory)
    report = {
        "campaign_id": doc["campaign_id"],
        "analyzed_at": analyzed_at,
        "ci_method": "cluster_bootstrap_by_scenario",
        "ci_level": "0.95",
        "bootstrap_resamples": b,
        "analysis_code_hash": code_hash(),
        "provenance": PROVENANCE[c.provenance],
        "metrics": rows,
        "hypotheses": hypotheses(res, confirmatory, prereg_ref),
    }
    try:
        schemas.check("eval/metrics_report.schema.json", report, "metrics_report.json")
        new_doc = {**doc, "status": "ANALYZED"}
        schemas.check("eval/campaign.schema.json", new_doc, "campaign.json")
    except StoreError as e:
        raise PublishRefused(str(e)) from e
    for m in rows:
        if sum(m.get("exclusions", {}).values()) != m["n_excluded"]:
            raise PublishRefused(f"{m['metric_id']}/{m['arm_id']}: exclusions don't sum to n_excluded")
    _atomic_write(results_dir / "metrics_report.json", json.dumps(report, indent=1, sort_keys=True) + "\n")
    _atomic_write(doc_path, json.dumps(new_doc, indent=1, sort_keys=True) + "\n")
    return report
