"""PROTOCOL § Scenarios: 20 dev scenarios, stratified by break type B1–B8, round-robin over types, lowest scenario
index first within a type. Excluded: the KG-09 few-shot sources, the KG-17 pilot set, anything not dev. Fails closed:
if a type runs out before the 20 are filled, nothing is written."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from sl_eval.pilot.draw import TYPES, Candidate, family
from sl_eval.runner.scenarios import list_hash

N_BAKEOFF = 20


class SelectError(ValueError):
    """The rule can't be met from the candidates: no list is written."""


def select(
    candidates: Sequence[Candidate], exclude: Iterable[str] = (), n: int = N_BAKEOFF, reserve: int = 0
) -> list[Candidate]:
    """`reserve`: dev scenarios that must stay free for a later disjoint list (the KG-17 pilot draws 20 that exclude
    this one). If they don't fit, refuse rather than write a list that leaves the pilot draw impossible."""
    skip = set(exclude)
    free = sum(1 for c in candidates if c.scenario_id not in skip)
    if reserve and free - n < reserve:
        raise SelectError(
            f"{free} eligible dev scenarios: {n} for the bake-off leaves {free - n}, but the KG-17 pilot needs "
            f"{reserve} disjoint ones. Needs a decision (Kunal): more dev scenarios, a smaller bake-off list, "
            "or an amendment that lets the pilot overlap the bake-off"
        )
    queues = {
        bt: sorted(
            (c for c in candidates if family(c.break_type) == bt and c.scenario_id not in skip), key=lambda c: c.index
        )
        for bt in TYPES
    }
    picks: list[Candidate] = []
    rnd = 0
    while len(picks) < n:
        for bt in TYPES:
            if len(picks) == n:
                break
            if rnd >= len(queues[bt]):
                raise SelectError(
                    f"{bt} has only {len(queues[bt])} eligible dev scenario(s); round {rnd + 1} needs more"
                )
            picks.append(queues[bt][rnd])
        rnd += 1
    return sorted(picks, key=lambda c: c.scenario_id)  # the split MANIFEST order (dir source keeps it)


def render_list(picks: Sequence[Candidate], excluded_from: dict[str, str]) -> str:
    ids = [c.scenario_id for c in picks]
    head = [
        "# KG-10 bake-off scenario list (dev split). Written by `make bakeoff-select` from PROTOCOL.md's fixed rule",
        "# (round-robin B1–B8, lowest scenario index first within a type); do not edit by hand.",
        f"# list_sha256: {list_hash(ids)}",
        *(f"# excluded: {name} {ref}" for name, ref in sorted(excluded_from.items())),
    ]
    return "\n".join([*head, *ids]) + "\n"
