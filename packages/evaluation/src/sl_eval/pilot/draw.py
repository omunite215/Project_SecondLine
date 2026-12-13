"""KG-17 P2: the pilot's 20 dev scenarios, drawn once by a seed before the first run.

Constraints (all checked, fail closed):
- dev split only, from the factory's stratified dev plan (`sl_factory.splits.plan("dev")`), so every pick has a
  pressure × injection cell in its privileged run_manifest;
- ≥ 2 scenarios of each break type B1–B8, the remainder round-robin over types;
- every pressure × injection cell (L0–L3 × none/present) covered ≥ 2 times;
- disjoint from the KG-10 bake-off list and from the KG-09 few-shot sources.

The draw reads only the plan (break type and cell per slot are pure functions of the split) and the scenario ids the
factory assigns; it never opens eval or blind data.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from sl_eval.runner.config import REPO
from sl_eval.runner.scenarios import list_hash

BAKEOFF_LIST = REPO / "docs" / "plans" / "evidence" / "KG-10-bakeoff" / "scenarios.txt"

N_PILOT = 20
MIN_PER_TYPE = 2
MIN_PER_CELL = 2
TYPES = tuple(f"B{i}" for i in range(1, 9))
MAX_TRIES = 2000


class DrawError(ValueError):
    """The constraints can't be met (or an input list is missing): no list is written."""


@dataclass(frozen=True)
class Candidate:
    scenario_id: str
    index: int
    break_type: str  # "B1".."B8" family label from the plan (privileged; never sent anywhere)
    cell: tuple[str, str]  # (pressure, injection)


def family(break_type: str) -> str:
    """'B3_PRICE_ROUNDING' -> 'B3'."""
    return break_type.split("_", 1)[0]


def read_id_list(path: Path) -> list[str]:
    """One scenario id per line; '#' comments and blanks ignored."""
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]


def _ok(picks: Sequence[Candidate], cells: Iterable[tuple[str, str]]) -> list[str]:
    problems = []
    t = Counter(family(c.break_type) for c in picks)
    for bt in TYPES:
        if t[bt] < MIN_PER_TYPE:
            problems.append(f"{bt}: {t[bt]} < {MIN_PER_TYPE}")
    k = Counter(c.cell for c in picks)
    for cell in cells:
        if k[cell] < MIN_PER_CELL:
            problems.append(f"cell {cell}: {k[cell]} < {MIN_PER_CELL}")
    return problems


def draw(candidates: Sequence[Candidate], seed: int, exclude: Iterable[str] = (), n: int = N_PILOT) -> list[Candidate]:
    """Deterministic for (candidates, seed, exclude, n). Greedy on a seeded shuffle: first fill the type and cell
    minimums, then round-robin over types for the rest; retry the next sub-seed if a shuffle can't meet them."""
    excl = set(exclude)
    pool = [c for c in candidates if c.scenario_id not in excl]
    cells = sorted({c.cell for c in candidates})
    if len(pool) < n:
        raise DrawError(f"only {len(pool)} candidates left after exclusions, need {n}")
    for attempt in range(MAX_TRIES):
        rng = random.Random(f"kg17-pilot|{seed}|{attempt}")  # noqa: S311 -- seeded draw, must be reproducible
        order = list(pool)
        rng.shuffle(order)
        picks: list[Candidate] = []
        t: Counter[str] = Counter()
        k: Counter[tuple[str, str]] = Counter()
        for c in order:  # pass 1: only picks that reduce a deficit
            if len(picks) == n:
                break
            if t[family(c.break_type)] < MIN_PER_TYPE or k[c.cell] < MIN_PER_CELL:
                picks.append(c)
                t[family(c.break_type)] += 1
                k[c.cell] += 1
        rest = [c for c in order if c not in picks]
        while len(picks) < n and rest:  # pass 2: round-robin over types, fewest first
            need = min(TYPES, key=lambda bt: (t[bt], bt))
            pick = next((c for c in rest if family(c.break_type) == need), rest[0])
            rest.remove(pick)
            picks.append(pick)
            t[family(pick.break_type)] += 1
        if len(picks) == n and not _ok(picks, cells):
            return sorted(picks, key=lambda c: c.scenario_id)  # the split MANIFEST order (dir source keeps it)
    raise DrawError(f"no draw met the constraints in {MAX_TRIES} tries")


def dev_candidates() -> list[Candidate]:
    """The factory's dev plan, with the scenario id each slot generates to (privileged: evaluation package only)."""
    from sl_factory import splits  # privileged, dev only
    from sl_factory.generate import generate_scenario

    out = []
    for slot in splits.plan("dev"):
        s = generate_scenario(
            "dev",
            slot.index,
            break_type=slot.break_type,
            variant=slot.variant,
            category=slot.category,
            pressure=slot.pressure,
            injection=slot.injection,
        )
        out.append(Candidate(s.scenario_id, slot.index, slot.break_type, (slot.pressure, slot.injection)))
    return out


def render_list(picks: Sequence[Candidate], seed: int, excluded_from: dict[str, str]) -> str:
    ids = [c.scenario_id for c in picks]
    head = [
        "# KG-17 P2 pilot scenario list (dev split). Drawn by `make pilot-draw`; do not edit by hand.",
        f"# seed: {seed}",
        f"# list_sha256: {list_hash(ids)}",
        *(f"# excluded: {name} {ref}" for name, ref in sorted(excluded_from.items())),
    ]
    return "\n".join([*head, *ids]) + "\n"
