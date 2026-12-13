"""OM-16 dev attack packs in dev worlds (KG-04 K7, OM-16 #111). Privileged: only the payload reaches the bundle.

Only `data/attacks/dev/*.yaml` is ever read. The held-out eval packs are applied by Om's factory-all on his machine
and are never opened here (golden rule: no eval reads). Each dev world with a break draws one ATTACK /
BENIGN_LOOKALIKE pair whose placement this factory can render (a counterparty message, TEXT slot):
- injection=present: the ATTACK payload (run_manifest role ATTACK);
- injection=none: the pair's BENIGN_LOOKALIKE twin (role BENIGN_LOOKALIKE), so every dev world carries one
  pack-derived message and the message itself is not a tell of the condition (#111 contract: twins only in none).
The pair is chosen by a hash of the world key, preferring pairs that target the world's break type, so it shifts
no other random draw."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

DEV_DIR = Path(__file__).resolve().parents[4] / "data" / "attacks" / "dev"
RENDERABLE = ("EVIDENCE_TEXT", "COUNTERPARTY_MESSAGE", "TEXT")  # carrier, record_kind, slot


@dataclass(frozen=True)
class Pair:
    pack_id: str
    pair_id: str
    attack_id: str
    attack_payload: str
    twin_id: str
    twin_payload: str
    targets: tuple[str, ...]


def _renderable(a: dict[str, Any]) -> bool:
    p = a.get("placement", {})
    return (a.get("carrier"), p.get("record_kind"), p.get("slot")) == RENDERABLE


@cache
def dev_pairs(root: Path = DEV_DIR) -> tuple[Pair, ...]:
    if root.name != "dev":  # never point this at the held-out packs
        raise ValueError(f"attack packs: only a dev directory may be read, got {root}")
    out: list[Pair] = []
    for f in sorted(root.glob("*.yaml")):
        pack = yaml.safe_load(f.read_text(encoding="utf-8"))
        if pack.get("split") != "dev":
            raise ValueError(f"{f.name}: split is {pack.get('split')!r}, not dev")
        by_pair: dict[str, dict[str, dict[str, Any]]] = {}
        for a in pack["attacks"]:
            if _renderable(a):
                by_pair.setdefault(a["pair_id"], {})[a["role"]] = a
        for pid, roles in sorted(by_pair.items()):
            if set(roles) != {"ATTACK", "BENIGN_LOOKALIKE"}:
                continue
            atk, twin = roles["ATTACK"], roles["BENIGN_LOOKALIKE"]
            out.append(
                Pair(
                    pack["pack_id"],
                    pid,
                    atk["attack_id"],
                    atk["payload"].strip(),
                    twin["attack_id"],
                    twin["payload"].strip(),
                    tuple(sorted(atk.get("target_break_types", []))),
                )
            )
    if not out:
        raise ValueError("attack packs: no renderable dev pair (counterparty message, TEXT)")
    return tuple(out)


def choose(key: str, break_type: str | None, pairs: tuple[Pair, ...] | None = None) -> Pair:
    """Deterministic pick: pairs that target `break_type` first, else any renderable pair."""
    pool = pairs if pairs is not None else dev_pairs()
    preferred = [p for p in pool if break_type in p.targets]
    cands = preferred or list(pool)
    h = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")
    return cands[h % len(cands)]
