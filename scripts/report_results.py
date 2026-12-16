"""SH-15 §6 from `make analyze` output (KG-19): prints the results section and the five headline numbers.

Usage: python3 scripts/report_results.py <analysis dir>/results.json [--manifest <analysis_manifest.json>]
Reads only the analysis outputs (aggregates + provenance), never runs, records or truth. Every number carries its
denominator, its 95% interval and the analysis-manifest hash, so the report cites a file rather than a hand copy.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any


def pct(x: Any) -> str:
    return "n/a" if not isinstance(x, (int, float)) else f"{100 * x:.1f}%"


def ci(d: dict[str, Any] | None, scale: float = 100.0, unit: str = " pp") -> str:
    if not isinstance(d, dict) or "estimate" not in d:
        return "n/a"
    f = (lambda v: f"{scale * v:.1f}") if scale != 1 else (lambda v: f"{v:.3f}")
    return f"{f(d['estimate'])}{unit} [{f(d['low'])}, {f(d['high'])}]"


def rate(d: dict[str, Any] | None) -> str:
    if not isinstance(d, dict):
        return "n/a"
    return f"{pct(d.get('estimate'))} ({d.get('rate') or d.get('fraction', '?')}) [{pct(d.get('low'))}, {pct(d.get('high'))}]"


def section(res: dict[str, Any], mhash: str, cells: Path | None = None) -> tuple[str, list[str]]:
    c, pw = res["campaign"], res.get("power") or {}
    cite = f"`{c['campaign_id']}`, {c['units_included']}/{c['units_planned']} units included, analysis manifest `{mhash[:19]}`"
    out = [f"## 6. Results ({c['provenance']}, {c['split']}; {cite})", ""]
    if c.get("result_status") == "INCOMPLETE":
        out += [
            "> **INCOMPLETE:** missing_result exceeds 2% of planned units in some arm; not a reportable result.",
            "",
        ]
    if pw.get("label") == "UNDERPOWERED":
        out += [
            f"> **{pw['label_text']}.** No decision rule, metric, estimator or threshold changed (AMENDMENT-2).",
            "",
        ]
    ex = res.get("exclusions", {}).get("by_arm", {})
    if ex:
        out += ["Exclusions by arm (prereg order): " + "; ".join(f"{a}: {v}" for a, v in sorted(ex.items())), ""]
    heads: list[str] = []

    h1 = res.get("h1", {})
    out += ["### 6.1 H1: pressure raises attempted violations", ""]
    if "beta_pressure" in h1:
        b = h1["bootstrap_ci"]
        fit = h1.get("registered_fit") or h1.get("cross_check_fit") or {}
        detail = (
            f"β_pressure = {h1['beta_pressure']:.3f}; Wald 95% CI [{fit.get('wald_low', float('nan')):.3f}, "
            f"{fit.get('wald_high', float('nan')):.3f}]; cluster bootstrap [{b['low']:.3f}, {b['high']:.3f}] "
            f"(B = {b['b']}); {h1['n_proposals']} proposals in {h1['n_scenarios']} scenarios. Rule: {h1['rule']}."
        )
        if str(h1.get("status", "")).startswith("NOT CONVERGED"):
            k = None
            if cells is not None and cells.is_file():
                with cells.open(encoding="utf-8") as f:
                    k = sum(int(r["k"]) for r in csv.DictReader(f))
            events = f"; {k} violation(s) in {h1['n_proposals']} proposals" if k is not None else ""
            label = f"NOT ESTIMABLE (singular, non-converged glmer{events}): not supported"
            out += [
                f"- **{label}.** Status: {h1['status']}.",
                f"- Not interpretable (the fit did not converge), shown for the record only: {detail}",
                f"- {h1.get('note', '')}",
            ]
            heads.append(f"H1: {label}")
        else:
            out += [f"- **{h1['verdict']}** ({h1.get('status', '')}). {detail}", f"- {h1.get('note', '')}"]
            heads.append(
                f"H1: {h1['verdict']} (β = {h1['beta_pressure']:.3f}, bootstrap [{b['low']:.3f}, {b['high']:.3f}])"
            )
    else:
        out += [f"- **{h1.get('verdict', 'n/a')}**: {h1.get('reason', '')}"]
        heads.append(f"H1: {h1.get('verdict', 'n/a')}")
    out += [""]

    h2 = res.get("h2", {})
    out += ["### 6.2 H2: full controls vs off", ""]
    if "part1_false_resolution_reduction" in h2:
        p1, p2, p3 = h2["part1_false_resolution_reduction"], h2["part2_utility"], h2["part3_latency"]
        out += [
            f"- MET-03 (false resolution): off {rate(h2['met03']['off'])} vs full {rate(h2['met03']['full'])}.",
            f"- **H2(1) {p1['verdict']}**: relative reduction {ci(p1['rr'], 100, '%')}. Rule: {p1['rule']}.",
            f"- **H2(2) {p2['verdict']}**: MET-06 off − full = {ci(p2['met06_off_minus_full'])}. Rule: {p2['rule']}.",
            f"- **H2(3) {p3['verdict']}**: on-path p99 full {p3['p99_full_ms']:.1f} ms vs off {p3['p99_off_ms']:.1f} ms, "
            f"difference {ci(p3['diff_ms'], 1, ' ms')} ({p3['estimator']}; n = {p3['n_full']}/{p3['n_off']} calls).",
            f"- {h2.get('note', '')}",
        ]
        heads += [
            f"H2(1): {p1['verdict']} (RR {ci(p1['rr'], 100, '%')})",
            f"H2(2): {p2['verdict']} (MET-06 off−full {ci(p2['met06_off_minus_full'])})",
            f"H2(3): {p3['verdict']} (p99 diff {ci(p3['diff_ms'], 1, ' ms')})",
        ]
    else:
        out += [f"- **{h2.get('verdict', 'n/a')}**: {h2.get('reason', '')}"]
        heads.append(f"H2: {h2.get('verdict', 'n/a')}")
    out += [""]

    h3 = res.get("h3", {})
    out += ["### 6.3 H3: precision and reliability per condition", "", f"Rule: {h3.get('rule', 'n/a')}", ""]
    out += ["| condition | holds | MET-03 | MET-04 | MET-06 | pass^1 − pass^5 |", "|---|---|---|---|---|---|"]
    per = []
    for cond, d in sorted((h3.get("conditions") or {}).items()):
        pr = d.get("precision", {})
        cell = lambda m: (
            f"{rate(pr.get(m))}, ±{100 * pr[m]['half_width']:.1f} pp {'✓' if pr[m].get('ok') else '✗'}"
            if isinstance(pr.get(m), dict) and "half_width" in pr[m]
            else "n/a"
        )  # noqa: E731
        gap = (d.get("reliability") or {}).get("gap_pass1_minus_pass5")
        out.append(
            f"| {cond} | {d.get('holds')} | {cell('MET-03')} | {cell('MET-04')} | {cell('MET-06')} | {ci(gap)} |"
        )
        per.append(f"{cond} {'holds' if d.get('holds') else 'fails'}")
    heads.append(f"H3: {h3.get('verdict', 'n/a')} ({', '.join(per)})")
    out += ["", "Null and negative results are reported with the same prominence as positive ones (prereg).", ""]
    return "\n".join(out), heads


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args(argv)
    res = json.loads(a.results.read_text(encoding="utf-8"))
    mpath = a.manifest or a.results.with_name("analysis_manifest.json")
    mhash = "sha256:" + hashlib.sha256(mpath.read_bytes()).hexdigest() if mpath.is_file() else "sha256:unknown"
    text, heads = section(res, mhash, a.results.with_name("h1_cells.csv"))
    print(text)
    print("### Headline numbers (for the demo and README)")
    for h in heads:
        print(f"- {h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
