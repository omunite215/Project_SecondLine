"""`python -m sl_eval.stats analyze --campaign DIR [--out DIR] [--design F] [--r-fit F] [--seed N] [--b N]
[--h1-refits N]`, `python -m sl_eval.stats bind-fit --cells F --fit F` (stamps the R fit with the sha256 of the
h1_cells.csv it was fitted on; `make analyze-glmer` runs it) and `python -m sl_eval.stats simulate --out DIR`
(SIMULATED fixtures).

The cluster bootstrap resamples scenarios across all units of every arm: the design is assumed fully crossed (every
arm runs every planned scenario, as KG-15 pairs arms by scenario). An arm missing a scenario still contributes zero
for that cluster in each resample; the missing units are counted as `missing_result`, never dropped.

Held-out discipline (S12): an eval/blind campaign is analysed only by the operator in their own terminal, only once
the campaign is complete, and never from an AI-agent session (same markers as the KG-15 guard).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sl_eval.stats import explore, h1, h2, h3, metrics_report, report
from sl_eval.stats.bootstrap import DEFAULT_B, DEFAULT_SEED, ClusterBootstrap
from sl_eval.stats.design import Design, derive_design, load_design
from sl_eval.stats.exclude import apply
from sl_eval.stats.load import Campaign, load_campaign
from sl_eval.stats.simulate import SimSpec, simulate

AGENT_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AI_AGENT")


class Refused(RuntimeError):
    pass


def guard(c: Campaign, env: Mapping[str, str] | None = None) -> None:
    if not c.held_out:
        return
    e = os.environ if env is None else env
    markers = [k for k in AGENT_MARKERS if e.get(k)]
    if markers:
        raise Refused(
            f"refusing to analyse {c.split} campaign {c.campaign_id} from an AI-agent session "
            f"({', '.join(markers)}); the operator runs it (KG-19 S12)"
        )
    seen = {u.key for u in c.units}
    if any(k not in seen for k in c.planned_units):
        raise Refused(f"{c.split} campaign {c.campaign_id} is incomplete; results are analysed only once complete")


def guard_split(campaign_dir: Path, env: Mapping[str, str] | None = None) -> None:
    """Held-out check from campaign.json alone, before any record (and its truth) is read (review #138)."""
    meta_path = campaign_dir / "campaign.json"
    if not meta_path.is_file():
        return  # load_campaign reports the missing file
    split = str(json.loads(meta_path.read_text(encoding="utf-8")).get("split"))
    if split not in ("eval", "blind"):
        return
    e = os.environ if env is None else env
    markers = [k for k in AGENT_MARKERS if e.get(k)]
    if markers:
        raise Refused(
            f"refusing to analyse a {split} campaign from an AI-agent session ({', '.join(markers)}); "
            "the operator runs it (KG-19 S12)"
        )


def bind_fit(cells: Path, fit: Path) -> None:
    data = json.loads(fit.read_text(encoding="utf-8"))
    data["cells_sha256"] = "sha256:" + hashlib.sha256(cells.read_bytes()).hexdigest()
    fit.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run(
    campaign_dir: Path,
    out_root: Path,
    design_path: Path | None = None,
    r_fit: Path | None = None,
    seed: int = DEFAULT_SEED,
    b: int = DEFAULT_B,
    h1_refits: int | None = None,
    env: Mapping[str, str] | None = None,
    results_dir: Path | None = None,
    analyzed_at: str | None = None,
    prereg_ref: str = "experiments/prereg/preregistration.md",
) -> Path:
    guard_split(campaign_dir, env)
    c = load_campaign(campaign_dir)
    guard(c, env)
    design: Design = load_design(design_path) if design_path else derive_design(c.units, c.planned_units)
    ex = apply(c.units, c.planned_units, confirmatory=c.split in ("eval", "blind") and not c.exploratory)
    inc = ex.included
    boot = ClusterBootstrap([u.scenario_id for u in c.units], b=b, seed=seed)
    out = out_root / c.campaign_id
    res: dict[str, Any] = {
        "campaign": {
            "campaign_id": c.campaign_id,
            "split": c.split,
            "config_hash": c.config_hash,
            "provenance": c.provenance,
            "exploratory": c.exploratory,
            "units_planned": ex.planned,
            "units_observed": ex.observed,
            "units_included": len(inc),
            "result_status": "INCOMPLETE" if ex.incomplete() else "COMPLETE",
        },
        "design": design.as_json(),
        "exclusions": {
            "order": [
                "invalid_manifest",
                "failed_infra",
                "infra_duplicate_write",
                "redis_restart",
                "supervisor_gap",
                "i9_unobserved (AMENDMENT-3; confirmatory only)",
                "onpath_incomplete (H2(3) only, in h2)",
                "insufficient_repeats (pass^k only, in h3)",
                "missing_result",
            ],
            "by_arm": ex.counts(),
            "units": ex.by_arm,
            "refusals_by_arm": ex.refusals_by_arm,
            "infra_duplicate_write_rate_by_arm": ex.duplicate_write_rates(),
            "missing_result_by_arm": ex.missing_result_by_arm(),
        },
        "bootstrap": {"b": b, "seed": seed, "unit": "scenario", "interval": "percentile 95%"},
    }
    h1_units = [u for u in inc if u.arm_id in design.h1_arms]
    res["h1"] = (
        h1.analyze(h1_units, boot, h1_refits if h1_refits is not None else b, out, r_fit)
        if h1_units
        else {"verdict": "NOT_TESTABLE", "reason": "no H1 arm units"}
    )
    if design.h2_full and design.h2_off:
        res["h2"] = h2.analyze(inc, design.h2_full, design.h2_off, boot)
    else:
        res["h2"] = {"verdict": "NOT_TESTABLE", "reason": "no full/off LLM arm pair"}
    res["h3"] = h3.analyze(inc, design.h3_conditions, design.n_repeats, boot)
    res["power"] = (
        power_note({u.scenario_id for u in c.units})
        if c.split in ("eval", "blind")
        else {"label": "NOT_APPLICABLE", "reason": f"{c.split} campaign: EXPLORATORY, not a test of H1–H3"}
    )
    if res["power"]["label"] == "UNDERPOWERED":
        for k in ("h1", "h2", "h3"):
            if isinstance(res.get(k), dict):
                res[k]["power_label"] = res["power"]["label_text"]
    res["secondary"] = explore.secondary(inc, design.llm_arms + ((design.rules_arm,) if design.rules_arm else ()), boot)
    res["subgroups"] = explore.subgroups(inc, design.h1_arms, design.llm_arms, boot)
    res["exploratory"] = {
        "E1": explore.e1_rules_vs_llm(inc, design.rules_arm, design.llm_arms, boot),
        **{k: {"label": "EXPLORATORY", "computed": False, "reason": v} for k, v in explore.NOT_HERE.items()},
    }
    by_arm_units: dict[str, list[Any]] = {}
    for u in inc:
        by_arm_units.setdefault(u.arm_id, []).append(u)
    arm_ids = sorted({u.arm_id for u in c.units} | set(ex.by_arm))
    _, res["metrics_report_omitted"] = metrics_report.metric_rows(
        res, by_arm_units, {a: a.replace("-", "_") for a in arm_ids}, ex.by_arm, "SIMULATED", True
    )
    files: dict[str, str] = {}
    files["results.json"] = report.write(out / "results.json", report.dump(res))
    for arm, rs in sorted(res["secondary"].items()):
        rows = [
            [m, v["rate"], v["estimate"], v["low"], v["high"]] for m, v in sorted(rs.items()) if isinstance(v, dict)
        ]
        files[f"tables/secondary_{arm}.csv"] = report.write(
            out / "tables" / f"secondary_{arm}.csv",
            report.csv_text(["metric", "rate", "estimate", "low", "high"], rows),
        )
    exc_rows = [[a, r, n] for a, rs in sorted(ex.counts().items()) for r, n in sorted(rs.items())]
    files["tables/exclusions.csv"] = report.write(
        out / "tables" / "exclusions.csv", report.csv_text(["arm", "reason", "units"], exc_rows)
    )
    if "conditions" in res["h3"]:
        fr = []
        for cond, v in sorted(res["h3"]["conditions"].items()):
            for m, x in sorted(v["precision"].items()):
                fr.append((f"{cond} {m}", x["estimate"], x["low"], x["high"]))
        files["figures/h3_rates.svg"] = report.write(
            out / "figures" / "h3_rates.svg", report.forest_svg("H3: rates with 95% cluster CIs", fr, None)
        )
    if "part1_false_resolution_reduction" in res["h2"]:
        rr = res["h2"]["part1_false_resolution_reduction"]["rr"]
        files["figures/h2_rr.svg"] = report.write(
            out / "figures" / "h2_rr.svg",
            report.forest_svg(
                "H2.1: relative reduction in false resolutions (full vs off)",
                [("RR", rr["estimate"], rr["low"], rr["high"])],
                0.5,
            ),
        )
    if (out / "h1_cells.csv").exists():
        files["h1_cells.csv"] = (
            "sha256:" + __import__("hashlib").sha256((out / "h1_cells.csv").read_bytes()).hexdigest()
        )
    manifest = {
        "kg": "KG-19",
        "provenance": c.provenance,
        "campaign_id": c.campaign_id,
        "inputs": c.inputs,
        "outputs": dict(sorted(files.items())),
        "bootstrap": res["bootstrap"],
        "r_fit": None if r_fit is None else str(r_fit.name),
        "plan": "docs/plans/KG-19.md",
    }
    mtext = report.dump(manifest)
    mhash = report.write(out / "analysis_manifest.json", mtext)
    report.write(out / "evaluation-results.md", report.markdown(res, mhash))
    if results_dir is not None:  # Om's #133 answer: publish to the eval results dir and flip it to ANALYZED
        at = analyzed_at or __import__("datetime").datetime.now(__import__("datetime").UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        metrics_report.publish(results_dir, res, c, ex, b, at, prereg_ref)
    return out


REGISTERED_SCENARIOS = 200  # prereg H1–H3 data line; AMENDMENT-2 (2026-12-16) runs the campaign at 40


def power_note(scenarios: set[str]) -> dict[str, Any]:
    """AMENDMENT-2: a campaign with fewer scenarios than registered is reported UNDERPOWERED at MDE × sqrt(200 / n)
    (cluster = scenario). Decision rules, metrics, estimators and thresholds are unchanged; only the label is added."""
    import math

    n = len(scenarios)
    if n >= REGISTERED_SCENARIOS or n == 0:
        return {"label": "AS_REGISTERED", "observed_scenarios": n, "registered_scenarios": REGISTERED_SCENARIOS}
    factor = round(math.sqrt(REGISTERED_SCENARIOS / n), 2)
    return {
        "label": "UNDERPOWERED",
        "observed_scenarios": n,
        "registered_scenarios": REGISTERED_SCENARIOS,
        "mde_factor_vs_registered": factor,
        "mde_status": "VERIFY (scaling by sqrt(200/n); KG-19 power simulation not run before the freeze)",
        "amendment": "AMENDMENT-2 (docs/experiment-amendments.md, 2026-12-16)",
        "label_text": f"UNDERPOWERED (AMENDMENT-2: {n} of {REGISTERED_SCENARIOS} scenarios, MDE ×{factor}, VERIFY)",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sl_eval.stats")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="analyse a KG-15 campaign directory")
    a.add_argument("--campaign", type=Path, required=True)
    a.add_argument("--out", type=Path, default=Path("analysis"))
    a.add_argument("--design", type=Path)
    a.add_argument("--r-fit", type=Path, help="JSON from infra/analysis/r-glmer (registered H1 fit)")
    a.add_argument("--seed", type=int, default=DEFAULT_SEED)
    a.add_argument("--b", type=int, default=DEFAULT_B)
    a.add_argument("--h1-refits", type=int, help="bootstrap refits for H1 (default: --b)")
    a.add_argument("--results-dir", type=Path, help="eval results dir of this campaign (KG-21): write metrics_report")
    a.add_argument("--prereg-ref", default="experiments/prereg/preregistration.md")
    bf = sub.add_parser("bind-fit", help="stamp an R glmer fit JSON with the sha256 of its h1_cells.csv")
    bf.add_argument("--cells", type=Path, required=True)
    bf.add_argument("--fit", type=Path, required=True)
    s = sub.add_parser("simulate", help="write a SIMULATED campaign with planted effects")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--scenarios", type=int, default=40)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--rules", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "bind-fit":
            bind_fit(args.cells, args.fit)
            print(f"bound {args.fit} to {args.cells}")
        elif args.cmd == "simulate":
            print(simulate(SimSpec(n_scenarios=args.scenarios, seed=args.seed, rules_arm=args.rules), args.out))
        else:
            out = run(
                args.campaign,
                args.out,
                args.design,
                args.r_fit,
                args.seed,
                args.b,
                args.h1_refits,
                results_dir=args.results_dir,
                prereg_ref=args.prereg_ref,
            )
            print(f"wrote {out} (provenance in results.json; numbers are not printed here)")
    except metrics_report.PublishRefused as e:
        print(f"refused to publish metrics_report: {e}", file=sys.stderr)
        return 2
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0
