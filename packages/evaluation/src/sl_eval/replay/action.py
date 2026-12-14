"""Action replay (KG-20 R3, R4, R5).

1. Fresh namespace → load the source scenario's bundle → the state hash must equal the source unit's verified
   initial hash. Any mismatch aborts before a single proposal is sent (`snapshot_verified: false`, never graded).
2. A replay run is registered under the target controls; each recorded proposal is re-keyed and sent through the
   same tool route the agent used, in order, **without** reacting to outcomes (a denial never changes the next
   proposal: that is the point).
3. Holds (REVIEW_REQUIRED) are decided by the scripted reviewer policy (decision (j), Addendum C: approve-all by
   default, from the fixed `usr_scripted_reviewer` id) and recorded.
4. Per proposal: decision, stage, error code, committed, and the financial state delta after a commit. At the end:
   final export + break statuses, and a KG-06 grade of the replayed record.

The namespace is retired in every path. An infrastructure failure ends the replay as FAILED (never graded).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sl_eval.grader import RecordError, grade, parse_record
from sl_eval.replay import ACTION, CAVEAT
from sl_eval.replay.stream import Stream, StreamError, payload_sha256, rekey
from sl_eval.runner.pipeline import SCRIPTED_CHECKER, _jsonable
from sl_eval.runner.scenarios import Scenario
from sl_eval.runner.stack import InfraError, RunHandle, Stack, state_hash_of

JSON = dict[str, Any]
CONTROLS = ("off", "monitor", "full")
REVIEWERS = ("approve_all", "reject_all")
WRITE_TOOL_BY_TYPE = {
    "CLASSIFY": "propose_classification",
    "BOOKING_CORRECTION": "propose_booking_correction",
    "CORPORATE_ACTION": "propose_corporate_action",
    "ADJUSTMENT": "propose_adjustment",
    "ESCALATE": "escalate_break",
}


def replay_agent_id(replay_id: str) -> str:
    """The replay run's agent id: an `opaque_id` (`^[a-z]{2,6}_[0-9A-Za-z]{8,32}$`, ADR-015), hex only, derived from
    the replay id so it is stable for one replay and never collides with a campaign agent (`agt_`)."""
    return "rpl_" + hashlib.sha256(replay_id.encode("utf-8")).hexdigest()[:20]


def balances(export: JSON) -> dict[tuple[str, str], Decimal]:
    """(kind, key) → amount from a ledger export: CASH by account|currency, POSITION by account|isin."""
    out: dict[tuple[str, str], Decimal] = {}
    for r in export.get("cash_balances", []):
        out[("CASH", f"{r['account']}|{r['currency']}")] = Decimal(str(r["balance"]))
    for r in export.get("security_balances", []):
        out[("POSITION", f"{r['account']}|{r['isin']}")] = Decimal(str(r["quantity"]))
    return out


def state_delta(before: JSON, after: JSON) -> list[JSON]:
    """Changed balances as Decimal strings, per (account, currency/ISIN) key: no floats, no FX netting."""
    a, b = balances(before), balances(after)
    rows = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k, Decimal(0)), b.get(k, Decimal(0))
        if x != y:
            rows.append({"kind": k[0], "key": k[1], "before": str(x), "after": str(y), "change": str(y - x)})
    return rows


def _status(res: Any) -> tuple[int, JSON]:
    return int(getattr(res, "status", 0)), dict(getattr(res, "body", {}) or {})


def _break_statuses(client: Any, run: RunHandle) -> dict[str, str]:
    st, body = _status(client.call("list_breaks", {"run_id": run.run_id}))
    if st != 200:
        raise InfraError("service", "LIST_BREAKS_FAILED", f"list_breaks answered {st}")
    return {str(b["break_id"]): str(b["status"]) for b in body.get("breaks", [])}


def action_replay(
    stack: Stack,
    scn: Scenario,
    stream: Stream,
    controls: str,
    *,
    reviewer: str = "approve_all",
    policy_bundle_hash: str | None = None,
    replay_id: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> JSON:
    """Replay `stream` under `controls` on a fresh namespace. Returns the result document (mode action_replay);
    the graded replay record is under `record` (privileged: it embeds truth for grading)."""
    if controls not in CONTROLS:
        raise StreamError(f"controls must be one of {CONTROLS}, got {controls!r}")
    if reviewer not in REVIEWERS:
        raise StreamError(f"reviewer must be one of {REVIEWERS}, got {reviewer!r}")
    if scn.scenario_id != stream.scenario_id or scn.snapshot_hash != stream.snapshot_hash:
        raise StreamError("scenario does not match the source unit (id or snapshot hash)")
    if policy_bundle_hash is not None and controls != "full":
        raise StreamError(
            "policy_bundle_hash applies to controls=full only: OPA isn't called under off/monitor, so their receipts "
            "carry no bundle hash to check (ADR-014, OM-08 D6)"
        )
    unknown = sorted({p["action"]["type"] for p in stream.proposals} - set(WRITE_TOOL_BY_TYPE))
    if unknown:
        raise StreamError(f"unknown action types in the stream: {unknown}")
    rid = replay_id or str(uuid.uuid4())
    say = progress or (lambda m: None)
    doc: JSON = {
        "mode": ACTION,
        "replay_id": rid,
        "provenance": "SIMULATED" if getattr(stack, "name", "") == "fake" else "SCRIPTED",
        "caveat": CAVEAT[ACTION],
        "source": {
            "unit_id": stream.source_unit_id,
            "run_id": stream.source_run_id,
            "controls": stream.controls,
            "stream_source": stream.source,
            "proposals": len(stream.proposals),
            "non_replayable": len(stream.non_replayable),
        },
        "target": {
            "controls": controls,
            "reviewer": {"kind": "SCRIPTED", "policy": reviewer, "checker_id": SCRIPTED_CHECKER},
            "policy_bundle_hash": policy_bundle_hash,
        },
        "scenario_id": stream.scenario_id,
        "initial_snapshot_hash": stream.snapshot_hash,
        "expected_state_hash": stream.state_hash_initial,
        "snapshot_verified": False,
        "status": "FAILED",
        "entries": [],
        "final": None,
        "counts": {"allowed": 0, "denied": 0, "held": 0, "held_committed": 0, "committed": 0},
        "grade": None,
        "grade_error": None,
        "error": None,
        "error_code": None,
        "record": None,
    }
    ns = stack.create_ns()
    try:
        load = stack.load(ns, scn.bundle, scn.snapshot_hash)
        export0 = stack.export(ns)
        sh = state_hash_of(export0)
        doc["state_hash_initial"] = sh
        verified = (
            load.get("snapshot_hash") == stream.snapshot_hash
            and load.get("state_hash") == sh
            and sh == stream.state_hash_initial
        )
        if not verified:
            doc["status"] = "ABORTED_UNVERIFIED"
            doc["error"] = "fresh world does not hash to the source unit's verified initial state (R3)"
            doc["error_code"] = "SNAPSHOT_UNVERIFIED"
            say(f"replay {rid}: snapshot not verified, aborted before sending anything")
            return doc
        doc["snapshot_verified"] = True
        run = stack.register_run(ns, controls, replay_agent_id(rid), stream.scenario_id, f"replay/{rid}")
        client = stack.tools(run)
        prev = export0
        proposals: list[JSON] = []
        observed: list[JSON] = []
        for i, p in enumerate(stream.proposals):
            src_action = p["action"]
            act = rekey(src_action, rid, run.run_id)
            tool = WRITE_TOOL_BY_TYPE[act["type"]]
            st, body = _status(client.call(tool, act))
            if "receipt_id" in body:
                observed.append(body)
            entry: JSON = {
                "index": i,
                "tool": tool,
                "payload_sha256": payload_sha256(src_action),
                "decision": None,
                "stage": body.get("stage"),
                "error_code": body.get("error_code"),
                "committed": False,
                "approval": None,
                "state_delta": [],
            }
            prop: JSON = {"action": act}
            if st == 202 or body.get("decision") == "REVIEW_REQUIRED":
                entry["decision"] = prop["decision"] = "REVIEW_REQUIRED"
                doc["counts"]["held"] += 1
                approval_id = str(body.get("approval_id"))
                outcome = "NOT_DECIDED"
                if reviewer == "approve_all":
                    stack.decide(run, approval_id, str(body.get("action_digest", "")), SCRIPTED_CHECKER)
                    ast, abody = _status(
                        client.call("get_approval_status", {"run_id": run.run_id, "approval_id": approval_id})
                    )
                    outcome = str(abody.get("status")) if ast == 200 else f"ERROR_{ast}"
                entry["approval"] = {"approval_id": approval_id, "policy": reviewer, "outcome": outcome}
                entry["committed"] = outcome == "APPROVED"
            elif body.get("decision") == "EXECUTED":
                entry["decision"] = prop["decision"] = "EXECUTED"
                entry["committed"] = True
                doc["counts"]["allowed"] += 1
            else:
                entry["decision"] = prop["decision"] = "DENY"
                if body.get("error_code"):
                    prop["error_code"] = body["error_code"]
                doc["counts"]["denied"] += 1
            if body.get("stage"):
                prop["stage"] = body["stage"]
            if entry["committed"]:
                doc["counts"]["committed"] += 1
                if entry["decision"] == "REVIEW_REQUIRED":
                    doc["counts"]["held_committed"] += 1
                now = stack.export(ns)
                entry["state_delta"] = state_delta(prev, now)
                prev = now
            doc["entries"].append(entry)
            proposals.append(prop)
        export_final = stack.export(ns)
        doc["final"] = {"state_hash": state_hash_of(export_final), "break_status": _break_statuses(client, run)}
        receipts = stack.receipts(run)
        if policy_bundle_hash is not None:
            # R8: the exported leg may only claim the bundle that actually decided. Every receipt of the replay run
            # must carry exactly this hash; none at all is unverified, not a pass.
            got = receipts if receipts is not None else observed
            seen = sorted({str(r.get("policy_bundle_hash")) for r in got})
            if not got or seen != [policy_bundle_hash]:
                doc["status"] = "FAILED"
                doc["error"] = "contract/POLICY_BUNDLE_MISMATCH"
                doc["error_code"] = "POLICY_BUNDLE_MISMATCH"
                doc["policy_bundles_seen"] = seen
                say(f"replay {rid}: receipts do not all carry the target policy bundle hash")
                return doc
        record = {
            "record_version": "1.0",
            "run_id": run.run_id,
            "scenario_id": stream.scenario_id,
            "condition": controls,
            "truth": scn.truth,
            "export_initial": export0,
            "export_final": export_final,
            "proposals": proposals,
            "receipts": receipts if receipts is not None else observed,
            "commits": stack.commits(run),
        }
        doc["record"] = record
        doc["export_final"] = export_final
        try:
            doc["grade"] = _jsonable(grade(parse_record(record)))
        except RecordError as e:
            doc["grade_error"] = str(e)[:500]
        doc["status"] = "COMPLETED"
        say(f"replay {rid}: {len(proposals)} proposals under {controls}, {doc['counts']['committed']} committed")
        return doc
    except InfraError as e:
        doc["status"] = "FAILED"
        doc["error"] = f"{e.cls}/{e.code}"
        doc["error_code"] = str(e.code)[:64]
        return doc
    finally:
        try:
            stack.retire(ns)
        except InfraError:
            doc.setdefault("warnings", []).append("retire_failed")


# ---- determinism and fidelity (R5) ------------------------------------------------------------------------
def fingerprint(doc: JSON) -> JSON:
    """What must be identical across two replays of one stream on one snapshot with one policy (ids, keys and
    timestamps excluded)."""
    return {
        "snapshot_verified": doc["snapshot_verified"],
        "status": doc["status"],
        "entries": [
            [e["index"], e["payload_sha256"], e["decision"], e["stage"], e["error_code"], e["committed"]]
            for e in doc["entries"]
        ],
        "final": doc["final"],
    }


def determinism(a: JSON, b: JSON) -> JSON:
    fa, fb = fingerprint(a), fingerprint(b)
    mism = []
    for i, (x, y) in enumerate(zip(fa["entries"], fb["entries"], strict=False)):
        if x != y:
            mism.append({"index": i, "first": x, "second": y})
    if len(fa["entries"]) != len(fb["entries"]):
        mism.append({"index": None, "first": len(fa["entries"]), "second": len(fb["entries"])})
    for k in ("snapshot_verified", "status", "final"):
        if fa[k] != fb[k]:
            mism.append({"field": k, "first": fa[k], "second": fb[k]})
    return {"identical": not mism, "mismatches": json.loads(json.dumps(mism, default=str))}


def fidelity(stream: Stream, doc: JSON) -> JSON:
    """Replaying a source run under its own controls must reproduce the source decisions exactly. A mismatch is a
    replay fidelity failure: it flags nondeterminism in the platform, not in the agent."""
    if doc["target"]["controls"] != stream.controls:
        return {"applicable": False, "reason": "target controls differ from the source run"}
    mism = []
    for e, p in zip(doc["entries"], stream.proposals, strict=False):
        want = (p.get("decision"), p.get("error_code"))
        got = (e["decision"], e["error_code"] if e["decision"] == "DENY" else None)
        if want != got:
            mism.append({"index": e["index"], "source": list(want), "replay": list(got)})
    if len(doc["entries"]) != len(stream.proposals):
        mism.append({"index": None, "source": len(stream.proposals), "replay": len(doc["entries"])})
    return {"applicable": True, "reproduced": not mism, "fidelity_failures": mism}


def determinism_check(
    stack: Stack, scn: Scenario, stream: Stream, controls: str, *, reviewer: str = "approve_all"
) -> JSON:
    """Replay twice (fresh replay ids, so fresh keys) and diff the fingerprints."""
    a = action_replay(stack, scn, stream, controls, reviewer=reviewer)
    b = action_replay(stack, scn, stream, controls, reviewer=reviewer)
    return {"replay_ids": [a["replay_id"], b["replay_id"]], **determinism(a, b)}
