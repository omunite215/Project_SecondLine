"""Units, seeds, execution order and shards (KG-15 E4, E13).

- A unit is (campaign_id, arm_id, scenario_id, repeat); `unit_id` is uuid5 of that key.
- The seed is H(campaign seed, scenario_id, repeat), deliberately independent of the arm, so arms are paired by
  scenario and seed (H2 pairing).
- Order inside a shard is a seeded hash order: no "all of arm X first" time confound (§14).
- `--shard i/n` takes the units whose H(scenario_id) mod n == i-1, so a scenario's arms and repeats stay on one
  machine and paired comparisons share hardware.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

UNIT_NS = uuid.UUID("5e7c0f1a-6b2d-4c8e-9a31-0d4b2f6e8c15")  # fixed namespace for unit ids (never change)


def _h(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:8], "big")


@dataclass(frozen=True, order=True)
class Unit:
    campaign_id: str
    arm_id: str
    scenario_id: str
    repeat: int
    scenario_index: int

    @property
    def key(self) -> str:
        return f"{self.campaign_id}/{self.arm_id}/{self.scenario_id}/{self.repeat}"

    @property
    def unit_id(self) -> str:
        return str(uuid.uuid5(UNIT_NS, self.key))


def unit_seed(campaign_seed: int, scenario_id: str, repeat: int) -> int:
    return _h("seed", campaign_seed, scenario_id, repeat) % 2**32


def expand(campaign_id: str, arms: list[dict[str, object]], scenarios: list[tuple[int, str]]) -> list[Unit]:
    units = [
        Unit(campaign_id, str(a["arm_id"]), sid, r, idx)
        for a in arms
        for idx, sid in scenarios
        for r in range(int(str(a["repeats"])))
    ]
    keys = [u.key for u in units]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate unit keys (a scenario listed twice?)")
    return units


def ordered(units: list[Unit], seed: int) -> list[Unit]:
    return sorted(units, key=lambda u: (_h("order", seed, u.key), u.key))


@dataclass(frozen=True)
class Shard:
    i: int  # 1-based
    n: int

    @classmethod
    def parse(cls, text: str | None) -> Shard:
        if not text:
            return cls(1, 1)
        try:
            a, b = text.split("/")
            s = cls(int(a), int(b))
        except ValueError as e:
            raise ValueError(f"--shard must look like i/n, got {text!r}") from e
        if not 1 <= s.i <= s.n:
            raise ValueError(f"--shard {text}: need 1 <= i <= n")
        return s

    @property
    def label(self) -> str:
        return f"{self.i}of{self.n}"

    def owns(self, scenario_id: str) -> bool:
        return _h("shard", scenario_id) % self.n == self.i - 1

    def select(self, units: list[Unit]) -> list[Unit]:
        return [u for u in units if self.owns(u.scenario_id)]
