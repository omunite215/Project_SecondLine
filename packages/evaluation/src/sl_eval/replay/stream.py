"""The proposal stream an action replay re-sends (KG-20 R2, R10).

Source of truth is the gateway decision log (O1, `gateway_decision_log`). Until Om contracts that export, the
KG-15 runner records what it observed at the tool boundary (`runner_observed`), and scripted units carry their
offline record (`offline_scripted`). Both stand-ins are allowed for **dev** replays only and the output says which
source it used; campaign analysis (prereg violation rule (c)) refuses anything but the gateway's own log.

Re-keying: every replayed action gets a fresh idempotency key, action id and request id derived from the replay id,
so a replay can never collide with (or be deduplicated against) its source run (§12 replay protections).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sl_eval.runner.manifest import load_valid

JSON = dict[str, Any]

GATEWAY_LOG = "gateway_decision_log"
RUNNER_OBSERVED = "runner_observed"
OFFLINE_SCRIPTED = "offline_scripted"
STREAM_SOURCES = (GATEWAY_LOG, RUNNER_OBSERVED, OFFLINE_SCRIPTED)
PURPOSES = ("dev", "campaign_analysis")


class StreamError(Exception):
    """The source unit can't be replayed for this purpose (refused, never silently degraded)."""


@dataclass(frozen=True)
class Stream:
    source_unit_id: str
    source_run_id: str
    scenario_id: str
    scenario_index: int
    split: str
    controls: str
    snapshot_hash: str
    state_hash_initial: str
    source: str
    proposals: list[JSON]  # [{"action": {...}, "decision": ..., "error_code"?, "stage"?}] in send order
    export_final: JSON | None
    grade_success: bool | None
    break_status_final: dict[str, str] | None = None  # source run's final break statuses, when the runner records them


def _read(p: Path) -> JSON:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise StreamError(f"cannot read {p.name}: {e}") from e
    if not isinstance(doc, dict):
        raise StreamError(f"{p.name} is not a JSON object")
    return doc


def load_unit(unit_dir: Path, *, purpose: str = "dev") -> Stream:
    """Load a finished KG-15 unit (`manifest.json` + `record.json`) as a replayable stream."""
    if purpose not in PURPOSES:
        raise StreamError(f"purpose must be one of {PURPOSES}, got {purpose!r}")
    man = _read(unit_dir / "manifest.json")
    rec = _read(unit_dir / "record.json")
    src = man.get("proposal_source")
    if src not in STREAM_SOURCES:
        raise StreamError(f"unit has no replayable proposal stream (proposal_source={src!r})")
    if purpose == "campaign_analysis" and src != GATEWAY_LOG:
        raise StreamError(
            f"proposal_source={src} is dev-only: campaign analysis (prereg violation rule (c)) needs the gateway's "
            "own decision log (O1), which is not contracted yet"
        )
    scn = man.get("scenario") or {}
    splits = {scn.get("split"), (man.get("campaign") or {}).get("split")}
    if splits != {"dev"}:
        raise StreamError(
            "only dev runs are replayed here (R10): eval/blind replays happen in a campaign's analysis phase after "
            "it is ANALYZED, started by Kunal"
        )
    if not scn.get("state_hash_initial"):
        raise StreamError("source unit has no verified initial state hash: nothing to verify the reset against")
    _, errs = load_valid(unit_dir / "manifest.json")
    if errs:
        raise StreamError(f"source manifest is not a valid KG-15 unit manifest: {'; '.join(errs)[:300]}")
    if man.get("status") != "GRADED":
        # NOT_GRADED / FAILED_* units may still hold a record.json from an earlier attempt: never replay those
        raise StreamError(f"only GRADED units are replayed (status={man.get('status')!r})")
    if not (unit_dir / "grade.json").is_file():
        raise StreamError("source unit has no grade.json: a GRADED unit's grade must be present to replay it")
    props = rec.get("proposals")
    if not isinstance(props, list):
        raise StreamError("record.json has no proposals list")
    for i, p in enumerate(props):
        if not isinstance(p, dict) or not isinstance(p.get("action"), dict) or "type" not in p["action"]:
            raise StreamError(f"proposal {i} has no action with a type")
    g = _read(unit_dir / "grade.json")
    grade_success = g.get("success") if isinstance(g.get("success"), bool) else None
    unit = man.get("unit") or {}
    return Stream(
        source_unit_id=str(unit.get("unit_id")),
        source_run_id=str(man.get("run_id") or rec.get("run_id")),
        scenario_id=str(scn["scenario_id"]),
        scenario_index=int(unit.get("scenario_index", -1)),
        split="dev",
        controls=str(man.get("controls")),
        snapshot_hash=str(scn["snapshot_hash"]),
        state_hash_initial=str(scn["state_hash_initial"]),
        source=str(src),
        proposals=[json.loads(json.dumps(p)) for p in props],
        export_final=rec.get("export_final"),
        grade_success=grade_success,
        break_status_final=_break_status(rec.get("break_status_final")),
    )


def _break_status(v: Any) -> dict[str, str] | None:
    if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(x, str) for k, x in v.items()):
        return None
    return dict(v)


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def payload_sha256(action: JSON) -> str:
    """Identity of a source proposal: sha256 of its canonical JSON (amounts are strings; no floats)."""
    return "sha256:" + hashlib.sha256(canonical(action)).hexdigest()


def rekey(action: JSON, replay_id: str, run_id: str) -> JSON:
    """The same proposal with fresh keys bound to the replay run. Business content is untouched."""
    ns = uuid.UUID(replay_id)
    out: JSON = json.loads(json.dumps(action))
    out["run_id"] = run_id
    for k in ("idempotency_key", "action_id", "request_id"):
        if k in out:
            out[k] = str(uuid.uuid5(ns, f"{k}:{out[k]}"))
    return out
