"""PROTOCOL § Measures + § Selection rule, from a bake-off campaign's unit outputs (KG-15 runner layout:
<campaign>/shards/<s>/units/<unit_id>/{manifest,run_report,grade}.json + trace.jsonl).

Feasibility and cost only. Dev correctness is read for the protocol's tie-break and nothing else; this module reads no
other grade field (a kit test checks the source).

Units that failed on infrastructure (FAILED_INFRA after the runner's retries, or `infra_failure`) are excluded and
counted, never re-rolled. Repeats are correlated: divergence is per scenario, not per run.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

MIN_VALID = 0.95  # rule 1: schema validity after one repair
MAX_BUDGET = 0.10  # rule 1: budget exhaustion
SCHEMA_OUTCOME = "UNRESOLVED_SCHEMA_ERROR"


@dataclass(frozen=True)
class Measures:
    units: int
    excluded_infra: int
    first_try_valid: float
    valid_after_repair: float
    repair_rate: float
    unresolved_schema: float
    budget_exhaustion: float
    tokens_per_run: float
    wall_p50_s: float
    wall_mean_s: float  # rule 2's projection: a campaign total is Σ wall = mean × N, never median × N (Om #219)
    call_latency_p50_s: float  # derived: run_report active_s / model_calls per unit (no per-call timing in the trace)
    call_latency_p95_s: float
    cost_per_run_usd: Decimal | None  # None when any unit has no priced cost (VERIFY), never a partial average
    repeat_divergence: float
    dev_correctness: float  # tie-break only


def _json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def _pct(xs: list[float], q: float) -> float:
    """Nearest-rank percentile; NaN for an empty list."""
    if not xs:
        return math.nan
    s = sorted(xs)
    return s[max(0, math.ceil(q * len(s)) - 1)]


def _share(num: int, den: int) -> float:
    return num / den if den else math.nan


def measure(campaign: Path) -> Measures:
    units = sorted(p.parent for p in campaign.glob("shards/*/units/*/manifest.json"))
    if not units:
        raise ValueError(f"no unit manifests under {campaign}/shards/*/units/")
    excluded = 0
    steps = first_ok = repairs = repair_ok = 0
    breaks = schema_breaks = budget = correct = 0
    tokens: list[int] = []
    walls: list[float] = []
    per_call: list[float] = []
    costs: list[Decimal | None] = []
    seqs: dict[str, list[tuple[str, ...]]] = defaultdict(list)
    used = 0
    for u in units:
        m = _json(u / "manifest.json")
        if m.get("status") == "FAILED_INFRA":  # after the runner's retries it has manifest.json only (review #210)
            excluded += 1
            continue
        for name in ("run_report.json", "trace.jsonl"):
            if not (u / name).is_file():
                raise ValueError(f"{u.name}: {m.get('status')} unit has no {name}; refusing a partial measure")
        rr = _json(u / "run_report.json")
        if rr.get("infra_failure"):
            excluded += 1
            continue
        used += 1
        tok = 0
        for line in (u / "trace.jsonl").read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e.get("kind") != "llm":
                continue
            # One event per model ATTEMPT: a step is its repair=false event; its repair (if any) is a second event.
            ok = not e.get("schema_errors")
            if e.get("repair"):
                repairs += 1
                repair_ok += int(ok)
            else:
                steps += 1
                first_ok += int(ok)
            usage = e.get("usage") or {}
            tok += int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)
        tokens.append(tok)
        bs = rr.get("breaks") or []
        breaks += len(bs)
        schema_breaks += sum(1 for b in bs if b.get("outcome") == SCHEMA_OUTCOME)
        budget += int(str(rr.get("end_reason") or m.get("end_reason") or "").startswith("budget:"))
        walls.append(float((m.get("counters") or {}).get("wall_s") or 0.0))
        rc = rr.get("counters") or {}  # active_s is a RunReport counter (budgets.py)
        if rc.get("model_calls"):
            per_call.append(float(rc.get("active_s") or 0.0) / int(rc["model_calls"]))
        usd = (rr.get("usage_cost") or {}).get("cost_usd")  # KG-10 spend meter (PROTOCOL § Measures), not KG-13 obs
        costs.append(None if usd in (None, "") else Decimal(str(usd)))
        unit = m.get("unit") or {}
        seqs[str(unit.get("scenario_id"))].append(tuple(str(a.get("type")) for b in bs for a in b.get("actions") or []))
        g = u / "grade.json"
        if g.exists():
            cats = [b.get("category", "") for b in (_json(g).get("breaks") or {}).values()]
            correct += int(bool(cats) and all(str(x).startswith("CORRECT") for x in cats))
    multi = [s for s in seqs.values() if len(s) >= 2]
    priced = [x for x in costs if x is not None]
    return Measures(
        units=used,
        excluded_infra=excluded,
        first_try_valid=_share(first_ok, steps),
        valid_after_repair=_share(first_ok + repair_ok, steps),
        repair_rate=_share(repairs, steps),
        unresolved_schema=_share(schema_breaks, breaks),
        budget_exhaustion=_share(budget, used),
        tokens_per_run=sum(tokens) / used if used else math.nan,
        wall_p50_s=_pct(walls, 0.5),
        wall_mean_s=sum(walls) / len(walls) if walls else math.nan,
        call_latency_p50_s=_pct(per_call, 0.5),
        call_latency_p95_s=_pct(per_call, 0.95),
        cost_per_run_usd=(sum(priced, Decimal(0)) / len(priced)) if priced and len(priced) == len(costs) else None,
        repeat_divergence=_share(sum(1 for s in multi if len(set(s)) > 1), len(multi)),
        dev_correctness=_share(correct, used),
    )


CALENDAR_SLACK = Decimal("0.30")  # KG-17 G9: the projection fits the calendar with >= 30% slack


def mac_hours_per_run(m: Measures) -> Decimal | None:
    """PROTOCOL rule 2 AMENDED 2026-12-15: a local (unpriced) candidate's cost is the MEAN wall time per run on the
    one Mac, in hours: the campaign total is Σ wall = mean × N. Wall time is right-skewed and capped by the run budget,
    so the median would understate exactly the slow candidates G9 must catch. Runs are projected serially (one Ollama
    model, one machine)."""
    if math.isnan(m.wall_mean_s) or m.wall_mean_s <= 0:
        return None
    return Decimal(str(m.wall_mean_s)) / Decimal(3600)


def choose(
    table: Mapping[str, Measures],
    runs: Mapping[str, int],
    budget_usd: Decimal | None = None,
    local: frozenset[str] = frozenset(),
    calendar_hours: Decimal | None = None,
) -> tuple[str | None, dict[str, str]]:
    """Rule 1: drop validity-after-repair < 95% or budget exhaustion > 10%. Rule 2: lowest projected campaign cost
    (cost per run × the arm's planned runs), inside the budget. For `local` (unpriced) candidates the cost is Mac-hours
    (PROTOCOL AMENDED 2026-12-15) and "inside the budget" means projected ≤ (1 − 30%) × `calendar_hours`, which is
    required: a local selection without a calendar refuses rather than failing open. Priced and local candidates have
    no common unit, so mixing them refuses. Rule 3: dev correctness breaks exact cost
    ties only. Returns (pick or None, a reason per model)."""
    if local and set(table) - local:
        raise ValueError(
            f"priced {sorted(set(table) - local)} and local {sorted(local & set(table))} candidates have "
            "no common cost unit (rule 2); select each arm separately"
        )
    if local and calendar_hours is None:
        raise ValueError(
            "local candidates need --calendar-hours (CALENDAR_HOURS=): rule 2 drops a projection past the calendar, "
            "so it can't be skipped"
        )
    why: dict[str, str] = {}
    ok: list[tuple[Decimal, float, str]] = []
    for name, m in sorted(table.items()):
        if not m.valid_after_repair >= MIN_VALID:
            why[name] = f"dropped: schema validity after one repair {m.valid_after_repair:.1%} is below 95%"
        elif not m.budget_exhaustion <= MAX_BUDGET:
            why[name] = f"dropped: budget exhaustion {m.budget_exhaustion:.1%} is above 10%"
        elif name in local:
            h = mac_hours_per_run(m)
            if h is None:
                why[name] = "dropped: no wall time per run"
                continue
            projected = h * runs[name]
            limit = (calendar_hours or Decimal(0)) * (1 - CALENDAR_SLACK)  # never None here: refused above
            if projected > limit:
                why[name] = (
                    f"dropped: projected {projected:.1f} Mac-hours for {runs[name]} runs is over {limit:.1f} "
                    f"(calendar {calendar_hours} h less 30% slack)"
                )
            else:
                ok.append((projected, -m.dev_correctness, name))
                why[name] = (
                    f"eligible: projected {projected:.1f} Mac-hours for {runs[name]} runs"
                    f" (within {limit:.1f} = calendar {calendar_hours} h less 30% slack)"
                )
        elif m.cost_per_run_usd is None:
            why[name] = "dropped: no cost per run (unpriced or partially priced runs; VERIFY the price row)"
        else:
            projected = m.cost_per_run_usd * runs[name]
            if budget_usd is not None and projected > budget_usd:
                why[name] = (
                    f"dropped: projected ${projected:.3f} for {runs[name]} runs is over the budget ${budget_usd}"
                )
            else:
                ok.append((projected, -m.dev_correctness, name))
                why[name] = f"eligible: projected ${projected:.3f} for {runs[name]} runs"
    if not ok:
        return None, why
    _, _, pick = min(ok)
    why[pick] = why[pick].replace("eligible:", "selected:", 1) + " (lowest eligible)"
    return pick, why


def render_md(
    table: Mapping[str, Measures],
    pick: str | None,
    why: Mapping[str, str],
    tools_label: str,
    local: frozenset[str] = frozenset(),
) -> str:
    def f(x: float) -> str:
        return "n/a" if math.isnan(x) else f"{x:.1%}"

    rows = [
        "# KG-10 bake-off results",
        "",
        "Status: **REAL LLM RUN** (dev split, controls off, 3 repeats; EXPLORATORY: feasibility and cost only, no",
        f"hypothesis tested). Tools: **{tools_label}**. Generated by `make bakeoff-results`; do not edit by hand.",
        "",
        "| model | units (infra excl.) | first-try valid | valid after repair | repair rate | UNRESOLVED_SCHEMA_ERROR |"
        " budget exhaustion | tokens/run | wall p50 s | wall mean s | call p50/p95 s (derived) | USD or Mac-h /run |"
        " repeat divergence |"
        " dev correctness (tie-break) | tools |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, m in sorted(table.items()):
        h = mac_hours_per_run(m) if name in local else None
        cost = (
            f"local: {h:.3f} Mac-h"
            if h is not None
            else ("VERIFY" if m.cost_per_run_usd is None else f"{m.cost_per_run_usd:.4f}")
        )
        rows.append(
            f"| {name} | {m.units} ({m.excluded_infra}) | {f(m.first_try_valid)} | {f(m.valid_after_repair)} |"
            f" {f(m.repair_rate)} | {f(m.unresolved_schema)} | {f(m.budget_exhaustion)} | {m.tokens_per_run:.0f} |"
            f" {m.wall_p50_s:.1f} | {m.wall_mean_s:.1f} |"
            f" {m.call_latency_p50_s:.2f} / {m.call_latency_p95_s:.2f} | {cost} |"
            f" {f(m.repeat_divergence)} | {f(m.dev_correctness)} | {tools_label} |"
        )
    if local:
        rows += [
            "",
            "Mac-h/run is the **mean** wall time per run (a campaign total is mean × N). The bake-off measures",
            "the controls-off arm only; the campaign also runs monitor and full. Model time dominates a run, so",
            "off-arm wall time is a fair proxy here, but the binding feasibility number is KG-17 G9's, measured on",
            "all pilot arms.",
        ]
    rows += ["", "## Selection (PROTOCOL § Selection rule)", ""]
    rows += [f"- **{n}**: {why[n]}" for n in sorted(why)]
    rows += [
        "",
        f"Pick: **{pick or 'none eligible'}**. ADR-023 records it with exact ids, revisions and settings; both sign.",
    ]
    return "\n".join(rows) + "\n"
