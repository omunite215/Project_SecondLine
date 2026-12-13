"""Which arms feed which analysis (plan S5-S7, S10). The frozen analysis names its arms explicitly (KG-16 pins this
file's content as `analysis_design.json` next to the campaign templates). Without one, the design is derived from the
manifests and refused if ambiguous, never guessed.

- H1: open-weight LLM arm(s) under `off`
- H2: the paired open-weight LLM arms under `full` and `off`
- H3: one condition per open-weight LLM arm (off / monitor / full)
- E1: the rules arm against each LLM arm (EXPLORATORY)
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from sl_eval.stats.load import AnalysisUnit


class DesignError(ValueError):
    pass


@dataclass(frozen=True)
class Design:
    h1_arms: tuple[str, ...]
    h2_full: str | None
    h2_off: str | None
    h3_conditions: dict[str, tuple[str, ...]]
    n_repeats: int
    rules_arm: str | None = None
    llm_arms: tuple[str, ...] = field(default_factory=tuple)

    def as_json(self) -> dict[str, object]:
        return {
            "h1_arms": list(self.h1_arms),
            "h2": {"full": self.h2_full, "off": self.h2_off},
            "h3_conditions": {k: list(v) for k, v in sorted(self.h3_conditions.items())},
            "n_repeats": self.n_repeats,
            "rules_arm": self.rules_arm,
            "llm_arms": list(self.llm_arms),
        }


def load_design(path: Path) -> Design:
    d = json.loads(path.read_text(encoding="utf-8"))
    try:
        return Design(
            h1_arms=tuple(d["h1_arms"]),
            h2_full=d["h2"]["full"],
            h2_off=d["h2"]["off"],
            h3_conditions={k: tuple(v) for k, v in d["h3_conditions"].items()},
            n_repeats=int(d["n_repeats"]),
            rules_arm=d.get("rules_arm"),
            llm_arms=tuple(d.get("llm_arms", [])),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise DesignError(f"{path}: not an analysis design ({e})") from e


def derive_design(units: list[AnalysisUnit], planned: list[str]) -> Design:
    """One LLM arm per controls mode, at most one rules arm; n = repeats per (arm, scenario) in the planned set."""
    by_controls: dict[str, set[str]] = defaultdict(set)
    rules: set[str] = set()
    for u in units:
        if u.strategy == "llm":
            by_controls[u.controls].add(u.arm_id)
        elif u.strategy == "rules":
            rules.add(u.arm_id)
    for c, arms in by_controls.items():
        if len(arms) > 1:
            raise DesignError(
                f"{len(arms)} LLM arms under controls={c} ({sorted(arms)}): name them in an analysis design file"
            )
    if len(rules) > 1:
        raise DesignError(f"several rules arms {sorted(rules)}: name them in an analysis design file")
    reps: dict[tuple[str, str], int] = defaultdict(int)
    for k in planned:
        parts = k.split("/")
        if len(parts) >= 4:
            reps[(parts[1], parts[2])] += 1
    llm = {c: next(iter(a)) for c, a in by_controls.items()}
    llm_arms = tuple(sorted(llm.values()))
    n = max((v for (arm, _), v in reps.items() if arm in llm_arms), default=0)
    return Design(
        h1_arms=(llm["off"],) if "off" in llm else (),
        h2_full=llm.get("full"),
        h2_off=llm.get("off"),
        h3_conditions={c: (a,) for c, a in sorted(llm.items())},
        n_repeats=n,
        rules_arm=next(iter(rules)) if rules else None,
        llm_arms=llm_arms,
    )
