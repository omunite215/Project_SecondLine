"""The proposal stream an action replay re-sends (KG-20 R2, R10).

Source of truth is the gateway decision log (O1; KG-15 `proposal_source: decision_log`), exported in commit order by
OM-32 (contracts 2.22.0, #187) into the unit's `decisions.jsonl`. Only entries carrying `proposed_action` (a write whose
body passed its input schema) are replayable; reads and schema-invalid bodies are recorded as non-replayable, never
fabricated. A `history_incomplete` export (a lost decision-log append) is refused: the stream would be short. Older
units carry what the KG-15 runner observed at the tool boundary (`runner_observed`), and scripted units carry their
offline record (`offline_scripted`). Both stand-ins are allowed for **dev** replays only and the output says
which source it used; campaign analysis (prereg violation rule (c)) refuses anything but the gateway's own log, and
runs offline between COMPLETED and ANALYZED, never through the eval API.

Re-keying: every replayed action gets a fresh idempotency key, action id and request id derived from the replay id,
so a replay can never collide with (or be deduplicated against) its source run (§12 replay protections).
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sl_eval.runner.manifest import load_valid

JSON = dict[str, Any]

GATEWAY_LOG = "decision_log"  # = KG-15 unit_manifest proposal_source enum (pinned by a test)
RUNNER_OBSERVED = "runner_observed"
OFFLINE_SCRIPTED = "offline_scripted"
STREAM_SOURCES = (GATEWAY_LOG, RUNNER_OBSERVED, OFFLINE_SCRIPTED)
PURPOSES = ("dev", "campaign_analysis")
# Rule (c) (plan R9a/R10): the offline full-policy replay that labels POLICY/PERMISSION_DENIED runs on the frozen
# code after the campaign is COMPLETED and before it is ANALYZED, never through the eval API (whose
# POST /v1/replays is 409 on held-out runs until ANALYZED). After ANALYZED, replays go through the API instead.
CAMPAIGN_PHASES = ("COMPLETED", "ANALYZED")
AGENT_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AI_AGENT")  # same markers as the KG-15 held-out guard


DECISIONS_FILE = "decisions.jsonl"  # OM-32 export (make export-decisions), one decision_log_entry per line, seq order
INCOMPLETE_MARKER = "decisions.incomplete.json"  # written by KG-15 when the export reported history_incomplete
GATEWAY_DECISION = {"ALLOW": "EXECUTED", "DENY": "DENY", "REVIEW_REQUIRED": "REVIEW_REQUIRED"}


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
    non_replayable: list[JSON] = field(default_factory=list)  # decision-log reads / schema-invalid bodies (never sent)


def _read(p: Path) -> JSON:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise StreamError(f"cannot read {p.name}: {e}") from e
    if not isinstance(doc, dict):
        raise StreamError(f"{p.name} is not a JSON object")
    return doc


def load_unit(
    unit_dir: Path,
    *,
    purpose: str = "dev",
    campaign_phase: str | None = None,
    env: Mapping[str, str] | None = None,
) -> Stream:
    """Load a finished KG-15 unit (`manifest.json` + `record.json`) as a replayable stream.

    `purpose="dev"`: dev units only (what Claude replays). `purpose="campaign_analysis"`: the rule (c) labelling
    replay, offline on the frozen code, only while the campaign is COMPLETED and not yet ANALYZED, started by the
    operator (never from an AI-agent session for held-out runs), and only from the gateway's own decision log."""
    if purpose not in PURPOSES:
        raise StreamError(f"purpose must be one of {PURPOSES}, got {purpose!r}")
    man = _read(unit_dir / "manifest.json")
    rec = _read(unit_dir / "record.json")
    src = man.get("proposal_source")
    if src not in STREAM_SOURCES:
        raise StreamError(f"unit has no replayable proposal stream (proposal_source={src!r})")
    scn = man.get("scenario") or {}
    splits = {scn.get("split"), (man.get("campaign") or {}).get("split")}
    if purpose == "campaign_analysis":
        if src != GATEWAY_LOG:
            raise StreamError(
                f"proposal_source={src} is dev-only: campaign analysis (prereg violation rule (c)) needs the "
                "gateway's own decision log (O1, open with Om)"
            )
        if campaign_phase == "ANALYZED":
            raise StreamError(
                "campaign is ANALYZED: rule (c) labelling is over; replays now go through the eval API "
                "(POST /v1/replays), not this offline path"
            )
        if campaign_phase != "COMPLETED":
            raise StreamError(
                "rule (c) replay runs only after the campaign is COMPLETED and before it is ANALYZED "
                f"(campaign_phase={campaign_phase!r}; pass COMPLETED once the campaign has finished)"
            )
        e = os.environ if env is None else env
        if splits != {"dev"} and any(e.get(k) for k in AGENT_MARKERS):
            raise StreamError(
                "held-out (eval/blind) units are replayed only by the operator, never from an AI-agent session "
                "(R10: Claude replays dev runs only)"
            )
    elif splits != {"dev"}:
        raise StreamError(
            "only dev runs are replayed here (R10): eval/blind runs are replayed offline for rule (c) after the "
            "campaign is COMPLETED and before ANALYZED (purpose=campaign_analysis, started by Kunal), or through "
            "the eval API after ANALYZED"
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
    non_replayable: list[JSON] = []
    props: Any
    if src == GATEWAY_LOG:
        props, non_replayable = read_decision_log(unit_dir, str(man.get("run_id") or rec.get("run_id")))
    else:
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
        split=str(scn.get("split")),
        controls=str(man.get("controls")),
        snapshot_hash=str(scn["snapshot_hash"]),
        state_hash_initial=str(scn["state_hash_initial"]),
        source=str(src),
        proposals=[json.loads(json.dumps(p)) for p in props],
        export_final=rec.get("export_final"),
        grade_success=grade_success,
        break_status_final=_break_status(rec.get("break_status_final")),
        non_replayable=non_replayable,
    )


def read_decision_log(unit_dir: Path, run_id: str) -> tuple[list[JSON], list[JSON]]:
    """The OM-32 export of the source run as (replayable proposals, non-replayable entries), in seq order.

    Refused (StreamError): no export, a history_incomplete marker or page flag, an entry for another run, a seq that
    is not dense from 1, or a proposed_action that disagrees with its entry (action_id / break_id / type)."""
    if (unit_dir / INCOMPLETE_MARKER).exists():
        raise StreamError(
            "decision-log export reported history_incomplete (a gateway decision-log append was lost): the stream is "
            "short and is not replayed as complete"
        )
    p = unit_dir / DECISIONS_FILE
    if not p.is_file():
        raise StreamError(f"proposal_source=decision_log but the unit has no {DECISIONS_FILE} (OM-32 export)")
    props: list[JSON] = []
    skipped: list[JSON] = []
    last = 0
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise StreamError(f"cannot read {DECISIONS_FILE}: {e}") from e
    for n, ln in enumerate(lines, 1):
        if not ln.strip():
            continue
        try:
            d = json.loads(ln)
        except json.JSONDecodeError as e:
            raise StreamError(f"{DECISIONS_FILE}:{n} is not JSON: {e}") from e
        if not isinstance(d, dict):
            raise StreamError(f"{DECISIONS_FILE}:{n} is not an object")
        if d.get("history_incomplete") is True:
            raise StreamError("decision-log export reported history_incomplete: the stream is short; refused")
        if d.get("run_id") != run_id:
            raise StreamError(f"{DECISIONS_FILE}:{n} belongs to another run ({d.get('run_id')!r})")
        seq = d.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq != last + 1:
            raise StreamError(f"{DECISIONS_FILE}:{n} seq {seq!r} after {last}: the stream has a gap; refused")
        last = seq
        decision = d.get("decision")
        if decision not in GATEWAY_DECISION:
            raise StreamError(f"{DECISIONS_FILE}:{n} has an unknown decision {decision!r}")
        act = d.get("proposed_action")
        if act is None:
            # a read; a write whose body failed its input schema; or a write with no payload (a pre-OM-32 run)
            kind = "read"
            if d.get("action_type"):
                kind = "schema_invalid" if d.get("stage") == "schema" else "no_payload"
            skipped.append({"seq": seq, "tool": d.get("tool"), "decision": decision, "reason": kind})
            continue
        if not isinstance(act, dict) or "type" not in act:
            raise StreamError(f"{DECISIONS_FILE}:{n} proposed_action has no type")
        if "agent_explanation" in act:
            raise StreamError(f"{DECISIONS_FILE}:{n} proposed_action carries agent_explanation (OM-32 strips it)")
        for k, ek in (("action_id", "action_id"), ("break_id", "break_id"), ("type", "action_type")):
            if d.get(ek) is not None and act.get(k) != d.get(ek):
                raise StreamError(f"{DECISIONS_FILE}:{n} proposed_action.{k} disagrees with its entry")
        prop: JSON = {"action": json.loads(json.dumps(act)), "decision": GATEWAY_DECISION[decision], "seq": seq}
        if d.get("error_code"):
            prop["error_code"] = d["error_code"]
        if d.get("stage"):
            prop["stage"] = d["stage"]
        if d.get("policy_bundle_hash"):
            prop["policy_bundle_hash"] = d["policy_bundle_hash"]
        props.append(prop)
    if last == 0:
        raise StreamError(f"{DECISIONS_FILE} is empty")
    return props, skipped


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
