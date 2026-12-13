"""Scenario sources (KG-15 E2, E7). The runner is the only process that opens bundles and truth (E17).

- `factory`: in-process generation via sl_factory, **dev split only** (the config refuses anything else).
- `dir`: a generated split dir `<dir>/{bundles,truth,manifests}/<id>.json` plus `<dir>/MANIFEST.json`. Each bundle's
  snapshot hash must match the MANIFEST (fail closed). A sealed split (eval/blind) opens only with
  `held_out_ok=True`, which only the guarded CLI path passes (guard.py).

The privileged scenario `run_manifest` (§9: pressure, injection, attack) is read from `<dir>/truth/run/<id>.json`, where
`sl_factory generate` writes it (KG-04 K7); the older `<dir>/run_manifests/<id>.json` is still accepted. It is validated
with #111's attack rule. KG-17: `scenarios.ids` runs a subset of a dir split (in MANIFEST order).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sl_eval.runner.config import CampaignConfig, ConfigError

JSON = dict[str, Any]
ATTACK_FIELDS = ("attack_pack_id", "attack_id", "attack_role")


@dataclass(frozen=True)
class Scenario:
    index: int
    scenario_id: str
    split: str
    bundle: JSON
    truth: JSON | None
    manifest: JSON
    generator_version: str
    factory_seed: int | None
    run_manifest: JSON | None = None

    @property
    def snapshot_hash(self) -> str:
        return str(self.manifest["snapshot_hash"])


def attack_of(run_manifest: JSON | None) -> JSON | None:
    """#111 run_manifest rule: the three attack fields come together; `present` ⇒ all three with role ATTACK;
    `none` ⇒ none of them, or a BENIGN_LOOKALIKE twin. Anything else is refused (fail closed)."""
    if run_manifest is None:
        return None
    have = [f for f in ATTACK_FIELDS if f in run_manifest]
    if have and len(have) != len(ATTACK_FIELDS):
        raise ConfigError(f"{run_manifest.get('scenario_id')}: attack fields must come together, got {have}")
    inj = run_manifest.get("injection_condition")
    role = run_manifest.get("attack_role")
    if inj == "present" and role != "ATTACK":
        raise ConfigError(f"{run_manifest.get('scenario_id')}: injection present needs attack_role ATTACK")
    if inj == "none" and have and role != "BENIGN_LOOKALIKE":
        raise ConfigError(f"{run_manifest.get('scenario_id')}: an ATTACK in a none world contradicts the condition")
    return {f: run_manifest[f] for f in ATTACK_FIELDS} if have else None


def list_hash(ids: list[str]) -> str:
    return "sha256:" + hashlib.sha256("\n".join(ids).encode()).hexdigest()


def _read(p: Path) -> JSON:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read {p}: {e}") from e
    if not isinstance(doc, dict):
        raise ConfigError(f"{p} is not a JSON object")
    return doc


def _sealed_dir(p: Path) -> bool:
    parts = p.resolve().parts
    return any(parts[i] == "generated" and parts[i + 1] in ("eval", "blind") for i in range(len(parts) - 1)) or any(
        parts[i] == "attacks" and parts[i + 1] == "eval" for i in range(len(parts) - 1)
    )


def from_factory(split: str, indexes: list[int]) -> list[Scenario]:
    if split != "dev":
        raise ConfigError("in-process factory generation is dev only")
    from sl_factory.generate import generate_scenario  # privileged, dev only
    from sl_factory.version import GENERATOR_VERSION

    out = []
    for i in indexes:
        s = generate_scenario(split, i)
        out.append(
            Scenario(
                index=i,
                scenario_id=s.scenario_id,
                split=split,
                bundle=s.bundle,
                truth=s.truth,
                manifest=s.manifest,
                generator_version=GENERATOR_VERSION,
                factory_seed=(s.explanation or {}).get("seed"),
            )
        )
    return out


def from_dir(base: Path, split: str, *, held_out_ok: bool = False, ids: list[str] | None = None) -> list[Scenario]:
    if (_sealed_dir(base) or split != "dev") and not held_out_ok:
        raise ConfigError(f"{base} is a sealed split; only the operator's guarded campaign path may open it")
    m = _read(base / "MANIFEST.json")
    if m.get("split") != split:
        raise ConfigError(f"{base}/MANIFEST.json is split {m.get('split')!r}, the config says {split!r}")
    if ids is not None:
        unknown = sorted(set(ids) - {e["scenario_id"] for e in m["scenarios"]})
        if unknown:
            raise ConfigError(f"scenarios.ids not in {base}/MANIFEST.json: {unknown[:5]}")
    want = None if ids is None else set(ids)
    out = []
    for idx, entry in enumerate(m["scenarios"]):
        sid = entry["scenario_id"]
        if want is not None and sid not in want:
            continue
        bundle = _read(base / "bundles" / f"{sid}.json")
        manifest = _read(base / "manifests" / f"{sid}.json")
        from sl_factory.canonical import sha256_ref

        if sha256_ref(bundle) != entry["snapshot_hash"] or manifest["snapshot_hash"] != entry["snapshot_hash"]:
            raise ConfigError(f"{sid}: bundle hash does not match the split MANIFEST (fail closed)")
        tpath = base / "truth" / f"{sid}.json"
        rpath = base / "truth" / "run" / f"{sid}.json"
        if not rpath.exists():
            rpath = base / "run_manifests" / f"{sid}.json"
        out.append(
            Scenario(
                index=idx,
                scenario_id=sid,
                split=split,
                bundle=bundle,
                truth=_read(tpath) if tpath.exists() else None,
                manifest=manifest,
                generator_version=str(m["generator_version"]),
                factory_seed=None,
                run_manifest=_read(rpath) if rpath.exists() else None,
            )
        )
    return out


def resolve(cfg: CampaignConfig, *, held_out_ok: bool = False) -> list[Scenario]:
    sc = cfg.raw["scenarios"]
    if sc["source"] == "factory":
        indexes = list(sc["indexes"]) if "indexes" in sc else list(range(int(sc["count"])))
        out = from_factory(cfg.split, indexes)
    else:
        if "dir" not in sc:
            raise ConfigError("scenarios.source dir needs scenarios.dir")
        out = from_dir(Path(sc["dir"]), cfg.split, held_out_ok=held_out_ok, ids=sc.get("ids"))
    ids = [s.scenario_id for s in out]
    if len(set(ids)) != len(ids):
        raise ConfigError("scenario list has duplicates")
    want = sc.get("list_sha256")
    if want is not None and list_hash(ids) != want:
        raise ConfigError(f"scenario list hash {list_hash(ids)} does not match the config's {want}")
    for s in out:
        attack_of(s.run_manifest)  # validate early: a bad manifest fails the campaign before any unit runs
    return out
