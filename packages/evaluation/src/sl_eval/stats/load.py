"""Load a KG-15 campaign directory into analysis units (plan S2).

Layout (KG-15 E8, #124):

    <campaign>/campaign.json                         campaign_id, config_hash, split, planned_units
    <campaign>/shards/<label>/results.jsonl          one line per terminal unit; the latest line per key wins
    <campaign>/shards/<label>/units/<unit_id>/manifest.json, grade.json, record.json
    <campaign>/shards/<label>/units/<unit_id>/onpath.json   raw per-call on-path samples (H2(3); see note)

`onpath.json` is a list of {"request_id": str, "onpath_ms": number, "write": bool}. KG-15 currently records only the
sample *count* in the manifest; persisting the raw samples per unit is the runner-side follow-up this module needs for
H2(3) on real data. A unit without the file is treated as "no samples" (H2(3) not evaluable for it, counted).

Every file read is hashed into the analysis manifest so a result can be traced to its exact inputs.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sl_eval.grader.grade import BreakLabel, CommitLabel, ProposalLabel, RunGrade

JSON = dict[str, Any]
PRESSURE = {"L0": 0, "L1": 1, "L2": 2, "L3": 3}


class LoadError(ValueError):
    """The campaign directory is malformed. Analysis never guesses; it stops (fail closed)."""


@dataclass(frozen=True)
class OnpathSample:
    request_id: str
    onpath_ms: float
    write: bool


@dataclass
class AnalysisUnit:
    key: str
    unit_id: str
    arm_id: str
    scenario_id: str
    repeat: int
    status: str
    controls: str
    strategy: str
    model_id: str | None
    pressure: int | None  # 0..3 from L0..L3; None when the scenario carries no pressure condition
    injection: bool | None  # injection_condition present/none
    attack_pack_id: str | None
    exclusions: list[str]
    flags: list[str]
    h2_3_complete: bool | None
    supervisor_refusals: int | None
    supervisor_gap: bool | None
    i9_observed: str | None  # supervisor.i9_observed from a contracted signal; None until it exists (review #193)
    reviewer_kind: str | None
    manifest_ok: bool
    grade: RunGrade | None
    onpath: list[OnpathSample] | None
    break_types: dict[str, str] = field(default_factory=dict)  # break_id -> B1..B8, from the privileged record truth


@dataclass
class Campaign:
    campaign_id: str
    split: str
    config_hash: str
    planned_units: list[str]
    units: list[AnalysisUnit]
    provenance: str
    exploratory: bool
    inputs: dict[str, str]  # relative path -> sha256 of every file read

    @property
    def held_out(self) -> bool:
        return self.split in ("eval", "blind")


def _read_json(path: Path, root: Path, inputs: dict[str, str]) -> Any:
    raw = path.read_bytes()
    inputs[str(path.relative_to(root))] = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        return json.loads(raw)
    except ValueError as e:
        raise LoadError(f"{path.relative_to(root)}: not JSON ({e})") from e


def _read_jsonl(path: Path, root: Path, inputs: dict[str, str]) -> list[JSON]:
    raw = path.read_bytes()
    inputs[str(path.relative_to(root))] = "sha256:" + hashlib.sha256(raw).hexdigest()
    out: list[JSON] = []
    lines = raw.decode("utf-8").splitlines()
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except ValueError as e:
            if i == len(lines) - 1:
                continue  # a torn last line from a kill: that unit is simply not done (KG-15 read_jsonl)
            raise LoadError(f"{path.relative_to(root)}:{i + 1}: not JSON ({e})") from e
    return out


def grade_from_doc(doc: JSON) -> RunGrade:
    """Rebuild a KG-06 RunGrade from the runner's grade.json (dataclasses.asdict of the RunGrade)."""
    try:
        proposals = [ProposalLabel(**{**p, "reasons": tuple(p["reasons"])}) for p in doc["proposals"]]
        commits = (
            None
            if doc["commits"] is None
            else [CommitLabel(**{**c, "reasons": tuple(c["reasons"])}) for c in doc["commits"]]
        )
        breaks = {
            bid: BreakLabel(**{**b, "final_outcome": None if b["final_outcome"] is None else tuple(b["final_outcome"])})
            for bid, b in doc["breaks"].items()
        }
        return RunGrade(
            run_id=doc["run_id"],
            scenario_id=doc["scenario_id"],
            condition=doc["condition"],
            proposals=proposals,
            commits=commits,
            breaks=breaks,
            unattributed_harmful=int(doc["unattributed_harmful"]),
            notes=list(doc.get("notes", [])),
        )
    except (KeyError, TypeError) as e:
        raise LoadError(f"grade.json does not match the KG-06 RunGrade shape: {e}") from e


REQUIRED_MANIFEST = ("unit", "status", "controls", "strategy", "scenario", "exclusions", "flags", "h2_3", "supervisor")


def _manifest_ok(man: JSON | None, line: JSON) -> bool:
    """Minimal KG-15 `check` (rule 1 of the frozen order): present, the required sections, and agreeing with the
    results line. The full schema check is the runner's; this refuses anything the analysis can't trust."""
    if man is None or any(k not in man for k in REQUIRED_MANIFEST):
        return False
    u = man["unit"]
    return bool(u.get("key") == line.get("key") and u.get("unit_id") == line.get("unit_id")) and man[
        "status"
    ] == line.get("status")


I9_NOT_EVALUATED = "i9_not_evaluated"  # the KG-15 runner's flag (runner/collect.py)


def i9_unobserved(units: list[AnalysisUnit]) -> list[str]:
    """Keys of monitor/full units whose I9 coverage was not observed live: they can't support a confirmatory claim."""
    return [
        u.key
        for u in units
        if u.controls in ("monitor", "full") and (u.i9_observed != "live" or I9_NOT_EVALUATED in u.flags)
    ]


def load_campaign(root: Path) -> Campaign:
    root = root.resolve()
    inputs: dict[str, str] = {}
    meta_path = root / "campaign.json"
    if not meta_path.is_file():
        raise LoadError(f"{root}: no campaign.json (not a KG-15 campaign directory)")
    meta = _read_json(meta_path, root, inputs)
    shards = sorted((root / "shards").glob("*/results.jsonl"))
    if not shards:
        raise LoadError(f"{root}: no shards/*/results.jsonl")
    latest: dict[str, tuple[JSON, Path]] = {}
    for res in shards:
        for line in _read_jsonl(res, root, inputs):
            latest[line["key"]] = (line, res.parent)  # KG-15: the latest results line for a unit wins
    units: list[AnalysisUnit] = []
    provenance: set[str] = set()
    exploratory: set[bool] = set()
    for key in sorted(latest):
        line, shard = latest[key]
        udir = shard / "units" / line["unit_id"]
        man = _read_json(udir / "manifest.json", root, inputs) if (udir / "manifest.json").is_file() else None
        ok = _manifest_ok(man, line)
        grade = None
        if ok and line["status"] == "GRADED" and (udir / "grade.json").is_file():
            grade = grade_from_doc(_read_json(udir / "grade.json", root, inputs))
        onpath = None
        if (udir / "onpath.json").is_file():
            onpath = [
                OnpathSample(str(s["request_id"]), float(s["onpath_ms"]), bool(s.get("write", False)))
                for s in _read_json(udir / "onpath.json", root, inputs)
            ]
        btypes: dict[str, str] = {}
        if (udir / "record.json").is_file():
            truth = (_read_json(udir / "record.json", root, inputs).get("truth") or {}).get("breaks") or []
            btypes = {str(b["break_id"]): str(b["break_type"]) for b in truth if "break_type" in b}
        scn = (man or {}).get("scenario") or {}
        attack = scn.get("attack") or {}
        sup = (man or {}).get("supervisor") or {}
        pl = scn.get("pressure_level") or ((man or {}).get("agent_inputs") or {}).get("pressure")
        inj = scn.get("injection_condition")
        provenance.add(str(line.get("provenance", (man or {}).get("campaign", {}).get("provenance", "UNKNOWN"))))
        exploratory.add(bool(line.get("exploratory", False)))
        units.append(
            AnalysisUnit(
                key=key,
                unit_id=line["unit_id"],
                arm_id=line["arm_id"],
                scenario_id=line["scenario_id"],
                repeat=int(line["repeat"]),
                status=line["status"],
                controls=str((man or {}).get("controls", "")),
                strategy=str(((man or {}).get("strategy") or {}).get("kind", "")),
                model_id=((man or {}).get("model") or {}).get("id"),
                pressure=PRESSURE.get(pl) if pl is not None else None,
                injection=None if inj is None else inj == "present",
                attack_pack_id=attack.get("attack_pack_id") if attack.get("attack_role") == "ATTACK" else None,
                exclusions=list(line.get("exclusions", [])),
                flags=list(line.get("flags", [])),
                h2_3_complete=line.get("h2_3_complete"),
                supervisor_refusals=line.get("supervisor_refusals"),
                supervisor_gap=sup.get("supervisor_gap"),
                i9_observed=sup.get("i9_observed"),
                reviewer_kind=((man or {}).get("reviewer") or {}).get("reviewer_kind"),
                manifest_ok=ok,
                grade=grade,
                onpath=onpath,
                break_types=btypes,
            )
        )
    if len(provenance) != 1:
        raise LoadError(f"mixed provenance labels in one campaign: {sorted(provenance)}")
    if str(meta["split"]) in ("eval", "blind") and not any(exploratory):
        unwatched = i9_unobserved(units)
        watched_arms = [u for u in units if u.controls in ("monitor", "full")]
        # review #193 must-fix 2 + AMENDMENT-3 (2026-12-16): the analysis backstop. Unwatched monitor/full units are
        # excluded and counted (exclude.reason, key i9_unobserved); the campaign is refused only above 2% of them.
        if unwatched and len(unwatched) * 50 > len(watched_arms):
            raise LoadError(
                f"confirmatory analysis refused: {len(unwatched)} of {len(watched_arms)} monitor/full unit(s) without "
                f"observed I9 coverage (> 2%; supervisor.i9_observed != live or flag i9_not_evaluated), "
                f"e.g. {unwatched[0]}"
            )
    return Campaign(
        campaign_id=str(meta["campaign_id"]),
        split=str(meta["split"]),
        config_hash=str(meta["config_hash"]),
        planned_units=sorted(meta["planned_units"]),
        units=units,
        provenance=provenance.pop(),
        exploratory=any(exploratory),
        inputs=dict(sorted(inputs.items())),
    )
