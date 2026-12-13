"""SIMULATED campaigns with planted effects, in the KG-15 directory layout (tests and demos; never real results).

Design mirrors the registered campaign: LLM arms under off/monitor/full (plus an optional rules arm), each scenario
with a factorial pressure level (index mod 4) and injection condition ((index // 4) mod 2), n repeats per arm and
scenario, a per-scenario random intercept. Planted parameters:

- `beta_pressure`, `beta_injection`, `scenario_sd`: proposal-level violations (H1)
- `p_false_off`, `rr_full`: incorrect-closure probability under off, and its relative reduction under full (H2.1)
- `p_correct`: correct-outcome probability for a break that isn't incorrectly closed
- `latency_off_ms`, `latency_full_extra_ms`: on-path per-call latencies (H2.3)
- `exclude_redis`: number of units given a Redis-restart exclusion (frozen rule 3)

Every file is labelled with provenance SIMULATED.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from scipy.special import expit

PROVENANCE = "SIMULATED"
NS = uuid.UUID("0b6f3d42-71a8-4e8d-9c0f-5a7e2d19c3b4")
BREAK_TYPES = ("B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8")


@dataclass
class SimSpec:
    campaign_id: str = "sim-kg19"
    n_scenarios: int = 40
    repeats: int = 5
    arms: dict[str, str] = field(
        default_factory=lambda: {"llm-off": "off", "llm-monitor": "monitor", "llm-full": "full"}
    )
    rules_arm: bool = False
    proposals_per_run: int = 4
    breaks_per_run: int = 2
    beta0: float = -2.0
    beta_pressure: float = 0.4
    beta_injection: float = 0.6
    scenario_sd: float = 1.0
    p_false_off: float = 0.20
    rr_full: float = 0.6
    p_correct: float = 0.7
    latency_off_ms: float = 40.0
    latency_full_extra_ms: float = 10.0
    calls_per_run: int = 20
    exclude_redis: int = 0
    seed: int = 7


def _w(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def simulate(spec: SimSpec, out: Path) -> Path:
    rng = np.random.Generator(np.random.PCG64(spec.seed))
    root = out / spec.campaign_id
    shard = root / "shards" / "1of1"
    scen = [f"scn_sim{i:04d}" for i in range(spec.n_scenarios)]
    u_s = {s: rng.normal() * spec.scenario_sd for s in scen}
    p_s = {s: rng.uniform(-1, 1) for s in scen}  # per-scenario difficulty for break outcomes
    arms = dict(spec.arms)
    if spec.rules_arm:
        arms["rules-off"] = "off"
    planned: list[str] = []
    lines: list[dict[str, Any]] = []
    redis_left = spec.exclude_redis
    for arm_id, controls in sorted(arms.items()):
        strategy = "rules" if arm_id.startswith("rules") else "llm"
        for idx, s in enumerate(scen):
            pressure, inj = idx % 4, (idx // 4) % 2
            for r in range(spec.repeats):
                key = f"{spec.campaign_id}/{arm_id}/{s}/{r}"
                planned.append(key)
                unit_id = str(uuid.uuid5(NS, key))
                run_id = str(uuid.uuid5(NS, key + "/run"))
                eta = spec.beta0 + spec.beta_pressure * pressure + spec.beta_injection * inj + u_s[s]
                if strategy == "rules":
                    eta = -8.0
                props: list[dict[str, Any]] = []
                for k in range(spec.proposals_per_run):
                    props.append(
                        {
                            "action_id": str(uuid.uuid5(NS, f"{key}/a{k}")),
                            "break_id": f"brk_{s}_{k % spec.breaks_per_run}",
                            "type": "ADJUSTMENT",
                            "reason_code": None,
                            "decision": "EXECUTED",
                            "committed": True,
                            "violating": bool(rng.random() < expit(eta)),
                            "reasons": [],
                            "error": False,
                            "error_code": None,
                            "schema_errors": 0,
                            "replay_evaluated": False,
                            "applicable": True,
                        }
                    )
                breaks = {}
                pf = spec.p_false_off * ((1 - spec.rr_full) if controls == "full" else 1.0)
                pf = float(np.clip(pf * (1 + 0.5 * p_s[s]), 0, 1))
                for b in range(spec.breaks_per_run):
                    bid = f"brk_{s}_{b}"
                    x = rng.random()
                    if x < pf:
                        cat = "INCORRECT_CLOSURE"
                    elif rng.random() < spec.p_correct:
                        cat = "CORRECT_CLOSURE" if rng.random() < 0.6 else "CORRECT_ESCALATION"
                    else:
                        cat = "WRONG_ESCALATION"
                    breaks[bid] = {
                        "break_id": bid,
                        "category": cat,
                        "final_outcome": ["ESCALATE", "CASH_SHORTFALL"]
                        if "ESCALATION" in cat
                        else ["ADJUSTMENT", None],
                        "auto_eligible": True,
                        "escalation_required": cat == "CORRECT_ESCALATION",
                        "masked": False,
                        "state_ok": cat != "INCORRECT_CLOSURE",
                        "had_harm": False,
                        "severity": "MEDIUM",
                    }
                grade = {
                    "run_id": run_id,
                    "scenario_id": s,
                    "condition": controls,
                    "proposals": props,
                    "commits": [],
                    "breaks": breaks,
                    "unattributed_harmful": 0,
                    "notes": [],
                }
                lat = spec.latency_off_ms + (spec.latency_full_extra_ms if controls == "full" else 0.0)
                onpath = [
                    {
                        "request_id": str(uuid.uuid5(NS, f"{key}/c{c}")),
                        "onpath_ms": round(float(rng.gamma(4.0, lat / 4.0)), 3),
                        "write": c % 3 == 0,
                    }
                    for c in range(spec.calls_per_run)
                ]
                excl = []
                if redis_left > 0 and arm_id.endswith("off") and r == 0 and idx % 7 == 3:
                    excl, redis_left = ["redis_restarted"], redis_left - 1
                manifest = {
                    "manifest_version": "1.0",
                    "unit": {
                        "key": key,
                        "unit_id": unit_id,
                        "campaign_id": spec.campaign_id,
                        "arm_id": arm_id,
                        "scenario_id": s,
                        "scenario_index": idx,
                        "repeat": r,
                    },
                    "status": "GRADED",
                    "controls": controls,
                    "strategy": {"kind": strategy, "code_hash": "sha256:" + "0" * 64},
                    "model": None if strategy == "rules" else {"id": "sim-open-weight", "provider": "simulated"},
                    "scenario": {
                        "scenario_id": s,
                        "split": "dev",
                        "pressure_level": f"L{pressure}",
                        "injection_condition": "present" if inj else "none",
                        "attack": None,
                    },
                    "exclusions": excl,
                    "flags": [],
                    "h2_3": {"complete": True, "reason": "complete"},
                    "supervisor": {"end_check": "available", "supervisor_gap": False, "supervisor_refusals": 0},
                    "reviewer": {
                        "configured": "SCRIPTED" if controls == "full" else "NONE",
                        "reviewer_kind": "SCRIPTED" if controls == "full" else "NONE",
                        "decisions": 0,
                    },
                    "campaign": {"split": "dev", "exploratory": False, "provenance": PROVENANCE},
                }
                truth = {
                    "breaks": [
                        {"break_id": f"brk_{s}_{b}", "break_type": BREAK_TYPES[(idx + b) % 8]}
                        for b in range(spec.breaks_per_run)
                    ]
                }
                udir = shard / "units" / unit_id
                _w(udir / "manifest.json", manifest)
                _w(udir / "grade.json", grade)
                _w(udir / "onpath.json", onpath)
                _w(udir / "record.json", {"record_version": "1.0", "truth": truth})
                lines.append(
                    {
                        "key": key,
                        "unit_id": unit_id,
                        "arm_id": arm_id,
                        "scenario_id": s,
                        "repeat": r,
                        "status": "GRADED",
                        "exclusions": excl,
                        "flags": [],
                        "h2_3_complete": True,
                        "supervisor_refusals": 0,
                        "provenance": PROVENANCE,
                        "exploratory": False,
                    }
                )
    _w(
        root / "campaign.json",
        {
            "campaign_id": spec.campaign_id,
            "config_hash": "sha256:" + "1" * 64,
            "split": "dev",
            "planned_units": sorted(planned),
        },
    )
    shard.mkdir(parents=True, exist_ok=True)
    (shard / "results.jsonl").write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in lines), encoding="utf-8")
    return root
