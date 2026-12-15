"""KG-17 P2: the pilot's 20 dev scenarios, drawn once by a seed before the first run.

Constraints (all checked, fail closed):
- dev split only, from the factory's stratified dev plan (`sl_factory.splits.plan("dev")`), so every pick has a
  pressure × injection cell in its privileged run_manifest;
- ≥ 2 scenarios of each break type B1–B8, the remainder round-robin over types;
- every pressure × injection cell (L0–L3 × none/present) covered ≥ 2 times;
- disjoint from the KG-09 few-shot sources;
- overlap with the KG-10 bake-off list allowed but kept as small as the constraints let it be (P2 AMENDED 2026-12-15,
  Kunal's option (c): 38 eligible dev scenarios can't hold two disjoint lists of 20). The overlap is recorded in the
  list header and the pilot report.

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


def overlap(picks: Iterable[Candidate], avoid: Iterable[str]) -> int:
    return len({c.scenario_id for c in picks} & set(avoid))


def draw(
    candidates: Sequence[Candidate],
    seed: int,
    exclude: Iterable[str] = (),
    n: int = N_PILOT,
    avoid: Iterable[str] = (),
) -> list[Candidate]:
    """Deterministic for (candidates, seed, exclude, n, avoid). Greedy on a seeded shuffle: first fill the type and
    cell minimums, then round-robin over types for the rest; retry the next sub-seed if a shuffle can't meet them.

    `exclude` ids are never picked. `avoid` ids (the KG-10 bake-off list) may be picked, but each shuffle puts them
    after every other candidate, and of the shuffles that meet the constraints the one with the fewest `avoid` ids is
    kept (the first to reach the lower bound n - |non-avoid pool| stops the search)."""
    excl, av = set(exclude), set(avoid) - set(exclude)
    pool = [c for c in candidates if c.scenario_id not in excl]
    cells = sorted({c.cell for c in candidates})
    if len(pool) < n:
        raise DrawError(f"only {len(pool)} candidates left after exclusions, need {n}")
    floor = max(0, n - sum(1 for c in pool if c.scenario_id not in av))
    best: list[Candidate] | None = None
    for attempt in range(MAX_TRIES):
        rng = random.Random(f"kg17-pilot|{seed}|{attempt}")  # noqa: S311 -- seeded draw, must be reproducible
        order = list(pool)
        rng.shuffle(order)
        order.sort(key=lambda c: c.scenario_id in av)  # stable: shuffled non-avoid first, then shuffled avoid
        picks: list[Candidate] = []
        t: Counter[str] = Counter()
        k: Counter[tuple[str, str]] = Counter()
        for c in order:  # pass 1: only picks that reduce a deficit
            if len(picks) == n:
                break
            bt = family(c.break_type)
            if t[bt] < MIN_PER_TYPE or k[c.cell] < MIN_PER_CELL:
                # keep enough slots for the deficits this pick leaves (one pick closes at most one of each kind),
                # so the shuffled-last bake-off ids can still fill a type or cell only they have
                t2, k2 = t + Counter([bt]), k + Counter([c.cell])
                left = n - len(picks) - 1
                if left < sum(max(0, MIN_PER_TYPE - t2[x]) for x in TYPES) or left < sum(
                    max(0, MIN_PER_CELL - k2[x]) for x in cells
                ):
                    continue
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
            if best is None or overlap(picks, av) < overlap(best, av):
                best = picks
            if overlap(best, av) <= floor:
                break
    if best is None:
        raise DrawError(f"no draw met the constraints in {MAX_TRIES} tries")
    return sorted(best, key=lambda c: c.scenario_id)  # the split MANIFEST order (dir source keeps it)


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


def render_list(
    picks: Sequence[Candidate], seed: int, excluded_from: dict[str, str], overlaps: dict[str, str] | None = None
) -> str:
    ids = [c.scenario_id for c in picks]
    head = [
        "# KG-17 P2 pilot scenario list (dev split). Drawn by `make pilot-draw`; do not edit by hand.",
        f"# seed: {seed}",
        f"# list_sha256: {list_hash(ids)}",
        *(f"# excluded: {name} {ref}" for name, ref in sorted(excluded_from.items())),
        *(f"# overlap: {name} {ref}" for name, ref in sorted((overlaps or {}).items())),
    ]
    return "\n".join([*head, *ids]) + "\n"
