"""Campaign config (KG-15 E2, E3): load, validate, hash, freeze, refuse-on-change.

`config_hash` is sha256 over the canonical JSON of the parsed config (sorted keys, no whitespace, floats refused:
numbers in a config are integers, anything fractional is a Decimal string). Once the first unit of a campaign
starts, the config is frozen; a later invocation with a different hash is refused (NFR-07, ADR-008). A changed
design is a new campaign plus an `/amend`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).parent / "schemas" / "campaign_config.schema.json"
HELD_OUT = ("eval", "blind")
REPO = Path(__file__).resolve().parents[5]
FROZEN_PREREG = REPO / "experiments" / "prereg" / "frozen"


class ConfigError(ValueError):
    """The config is invalid, changed after freeze, or not allowed to run here. Always fatal (fail closed)."""


def canonical(obj: Any) -> bytes:
    """Canonical JSON for hashing. Our value space is strings, ints, bools, null, lists and objects with ASCII keys,
    where this equals RFC 8785 JCS. Floats are refused rather than serialised two ways."""

    def walk(o: Any) -> None:
        if isinstance(o, float):
            raise ConfigError("floats are not allowed; use a Decimal string")
        if isinstance(o, dict):
            for k, v in o.items():
                if not isinstance(k, str):
                    raise ConfigError(f"non-string key {k!r}")
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_ref(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj)).hexdigest()


@dataclass(frozen=True)
class CampaignConfig:
    raw: dict[str, Any]
    config_hash: str

    @property
    def campaign_id(self) -> str:
        return str(self.raw["campaign_id"])

    @property
    def split(self) -> str:
        return str(self.raw["split"])

    @property
    def held_out(self) -> bool:
        return self.split in HELD_OUT

    @property
    def seed(self) -> int:
        return int(self.raw["seed"])

    @property
    def arms(self) -> list[dict[str, Any]]:
        return list(self.raw["arms"])

    def arm(self, arm_id: str) -> dict[str, Any]:
        for a in self.raw["arms"]:
            if a["arm_id"] == arm_id:
                return dict(a)
        raise KeyError(arm_id)

    @property
    def reviewer(self) -> dict[str, Any]:
        return dict(self.raw.get("reviewer") or {"kind": "NONE"})

    @property
    def concurrency(self) -> int:
        return int(self.raw.get("concurrency", 1))


def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def parse_config(doc: Any) -> CampaignConfig:
    if not isinstance(doc, dict):
        raise ConfigError("a campaign config is a mapping")
    errs = sorted(_validator().iter_errors(doc), key=lambda e: list(e.absolute_path))
    if errs:
        raise ConfigError(
            "campaign config is not schema-valid: "
            + "; ".join(f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in errs[:5])
        )
    ids = [a["arm_id"] for a in doc["arms"]]
    if len(set(ids)) != len(ids):
        raise ConfigError("arm_id values must be unique")
    if doc["split"] != "dev" and doc["scenarios"]["source"] == "factory":
        raise ConfigError("in-process factory generation is dev only; held-out splits load from their frozen dir")
    check_agent_inputs(doc)
    check_supervisor(doc)
    return CampaignConfig(doc, sha256_ref(doc))


# OM-35 (ADR-014 Addendum E, contracts 2.23.0, #220): the ledger's :end-check publishes run_status.supervisor_i9, the
# OBSERVED I9 mode, and the runner records it per unit (manifest supervisor.i9_observed). `supervisor_i9` in the config
# stays a declaration: a confirmatory monitor/full campaign must still declare live, and every unit not observed live
# is flagged i9_not_evaluated (refused by the confirmatory analysis, sl_eval.stats.load).
I9_OBSERVED_SIGNAL = True


def check_supervisor(doc: dict[str, Any]) -> None:
    """A confirmatory campaign with monitor/full arms would claim suspense containment (I9) the runner cannot
    observe: refuse it, whatever `supervisor_i9` declares, until an observed I9 signal is contracted. Exploratory
    campaigns run and their monitor/full units carry the i9_not_evaluated flag."""
    watched = [a["arm_id"] for a in doc["arms"] if a["controls"] in ("monitor", "full")]
    if not watched or doc["exploratory"]:
        return
    if doc.get("supervisor_i9", "not_evaluated") != "live":
        raise ConfigError(
            "a confirmatory campaign with monitor/full arms needs supervisor_i9: live (the supervisor evaluates I9); "
            f"I9 is not_evaluated until the OM-34 token signer lands: {', '.join(watched)}"
        )
    if not I9_OBSERVED_SIGNAL:
        raise ConfigError(
            "supervisor_i9: live is declared, not observed: no contracted signal reports the supervisor's I9 mode yet, "
            f"so confirmatory monitor/full arms are refused: {', '.join(watched)}"
        )


def check_agent_inputs(doc: dict[str, Any]) -> None:
    """KG-09 inputs (review #124). `pressure` is an llm arm's condition only: a scripted or rules arm never passes
    it to anything, so setting one is refused rather than recorded nowhere. A confirmatory (non-exploratory) llm
    campaign must pin `prompt_hash` (the frozen prompt bundle the prereg names): the runner checks it before any
    unit and run_agent's freeze gate checks it again for eval/blind."""
    for a in doc["arms"]:
        if a["strategy"] != "llm" and "pressure" in a:
            raise ConfigError(f"arm {a['arm_id']}: pressure applies to llm arms only (strategy {a['strategy']})")
    llm = [a for a in doc["arms"] if a["strategy"] == "llm"]
    for a in llm:
        if a["model"].get("profile") and "settings" in a["model"]:
            # review #194: the profile's settings win at run time; an ignored block must not sit in the config hash
            raise ConfigError(f"arm {a['arm_id']}: model.settings next to model.profile; the profile sets sampling")
    if doc["split"] in HELD_OUT:
        unpinned = [a["arm_id"] for a in llm if not a["model"].get("profile_sha256")]
        if unpinned:
            raise ConfigError(
                f"eval/blind llm arms must pin model.profile_sha256 (the frozen KG-10 profile): {', '.join(unpinned)}"
            )
    if llm and not doc["exploratory"] and not doc.get("prompt_hash"):
        raise ConfigError(
            "a confirmatory llm campaign needs prompt_hash (the frozen KG-09 prompt bundle hash from the prereg)"
        )


def load_config(path: Path | str) -> CampaignConfig:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read {p}: {e}") from e
    try:
        doc = json.loads(text) if p.suffix == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot parse {p}: {e}") from e
    return parse_config(doc)


def check_prereg(cfg: CampaignConfig, *, frozen_root: Path = FROZEN_PREREG) -> None:
    """E3: eval/blind campaigns need a frozen prereg (KG-16). Dev campaigns may point at the draft."""
    if not cfg.held_out:
        return
    ref = (REPO / cfg.raw["prereg_ref"]).resolve()
    if not ref.is_relative_to(frozen_root.resolve()) or not ref.is_file():
        raise ConfigError(f"{cfg.split} campaigns need prereg_ref inside {frozen_root} (KG-16 freeze)")


def freeze(cfg: CampaignConfig, campaign_dir: Path, frozen_dir: Path, planned: list[str]) -> None:
    """Freeze on first start; refuse any later start whose config hash differs (E3)."""
    campaign_dir.mkdir(parents=True, exist_ok=True)
    meta_path = campaign_dir / "campaign.json"
    frozen = frozen_dir / f"{cfg.campaign_id}.json"
    for existing in (meta_path, frozen):
        if existing.exists():
            doc = json.loads(existing.read_text(encoding="utf-8"))
            have = doc.get("config_hash") if existing == meta_path else sha256_ref(doc)
            if have != cfg.config_hash:
                raise ConfigError(
                    f"campaign {cfg.campaign_id} is frozen with {have}; this config is {cfg.config_hash}. "
                    "A changed design is a new campaign plus an /amend."
                )
    if not frozen.exists():
        frozen_dir.mkdir(parents=True, exist_ok=True)
        frozen.write_text(json.dumps(cfg.raw, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if not meta_path.exists():
        meta = {
            "campaign_id": cfg.campaign_id,
            "config_hash": cfg.config_hash,
            "split": cfg.split,
            "planned_units": sorted(planned),
        }
        meta_path.write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    else:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if sorted(meta["planned_units"]) != sorted(planned):
            raise ConfigError("the planned unit set changed under a frozen config (scenario source drifted)")
