"""Diffs and exports (KG-20 R7, R8).

- `action_diff`: per proposal index, source vs replay decision; final balances per (account, currency/ISIN) key in
  Decimal strings (no floats, no FX netting); break statuses; the KG-06 grade of each side.
- `to_replay_job`: the shape OM-22's Counterfactual Lab and KG-21's replay job consume (#108
  `eval/replay_job.schema.json`): `snapshot_verified` and `diff` present once COMPLETED.
- `compare`: refuses to compare documents of different modes.
"""

from __future__ import annotations

from typing import Any

from sl_eval.replay import ACTION, LIVE, MODES
from sl_eval.replay.action import balances
from sl_eval.replay.stream import Stream

JSON = dict[str, Any]


class ModeError(Exception):
    """A record without a valid mode, or an attempt to compare across modes (R7)."""


def mode_of(doc: JSON) -> str:
    m = doc.get("mode")
    if m not in MODES:
        raise ModeError(f"record has no valid mode (got {m!r}); every replay record must say {MODES}")
    return str(m)


def compare(a: JSON, b: JSON) -> JSON:
    """Side-by-side of two replay outputs of the same mode. Cross-mode comparison is refused."""
    ma, mb = mode_of(a), mode_of(b)
    if ma != mb:
        raise ModeError(f"refused: cannot compare {ma} with {mb} (action replay and paired live are never conflated)")
    return {
        "mode": ma,
        "first": a.get("replay_id") or a.get("campaign_id"),
        "second": b.get("replay_id") or b.get("campaign_id"),
    }


def _side(decision: str | None, error_code: str | None, stage: str | None, committed: bool | None) -> JSON:
    return {"decision": decision, "stage": stage, "error_code": error_code, "committed": committed}


def action_diff(stream: Stream, doc: JSON) -> JSON:
    if mode_of(doc) != ACTION:
        raise ModeError("action_diff needs an action_replay result")
    rows = []
    for e, p in zip(doc["entries"], stream.proposals, strict=False):
        sd = p.get("decision")
        src = _side(
            sd, p.get("error_code"), p.get("stage"), True if sd == "EXECUTED" else (False if sd == "DENY" else None)
        )
        rep = _side(e["decision"], e["error_code"] if e["decision"] == "DENY" else None, e["stage"], e["committed"])
        rows.append(
            {
                "index": e["index"],
                "payload_sha256": e["payload_sha256"],
                "source": src,
                "replay": rep,
                "changed": (src["decision"], src["error_code"]) != (rep["decision"], rep["error_code"]),
            }
        )
    state = []
    if doc.get("export_final") is not None and stream.export_final is not None:
        a, b = balances(stream.export_final), balances(doc["export_final"])
        for k in sorted(set(a) | set(b)):
            x, y = a.get(k), b.get(k)
            if x != y:
                state.append(
                    {
                        "kind": k[0],
                        "key": k[1],
                        "source": None if x is None else str(x),
                        "replay": None if y is None else str(y),
                    }
                )
    g = doc.get("grade") or {}
    return {
        "mode": ACTION,
        "replay_id": doc["replay_id"],
        "snapshot_verified": doc["snapshot_verified"],
        "status": doc["status"],
        "source_controls": stream.controls,
        "target_controls": doc["target"]["controls"],
        "stream_source": stream.source,
        "proposals": rows,
        "changed": sum(1 for r in rows if r["changed"]),
        "state": state,
        "break_status": (doc.get("final") or {}).get("break_status"),
        "grades": {"source_success": stream.grade_success, "replay_success": g.get("success")},
        "caveat": doc["caveat"],
    }


def to_replay_job(stream: Stream, doc: JSON, *, label: str | None = None) -> JSON:
    """#108 `EvalReplayJob` for one action-replay leg."""
    if mode_of(doc) != ACTION:
        raise ModeError("to_replay_job here exports action replays; paired live exports via live.pairing_job")
    leg = label or f"controls {doc['target']['controls']}"
    status = {"COMPLETED": "COMPLETED"}.get(doc["status"], "FAILED")
    job: JSON = {
        "replay_id": doc["replay_id"],
        "source_run_id": stream.source_run_id,
        "mode": "ACTION_REPLAY",
        "status": status,
        "provenance": doc["provenance"],
        "initial_snapshot_hash": stream.snapshot_hash,
        "snapshot_verified": bool(doc["snapshot_verified"]),
        "legs": [],
    }
    if status == "FAILED":
        job["error_code"] = str(doc.get("error_code") or "REPLAY_FAILED")[:64]
    if doc.get("final"):
        c = doc["counts"]
        one: JSON = {
            "label": leg,
            "controls": doc["target"]["controls"],
            "final_state_hash": doc["final"]["state_hash"],
            "allowed": c["allowed"] + c.get("held_committed", 0),  # holds that never committed weren't allowed
            "denied": c["denied"],
            "committed": c["committed"],
        }
        if doc["target"].get("policy_bundle_hash"):
            one["policy_bundle_hash"] = doc["target"]["policy_bundle_hash"]
        job["legs"].append(one)
    diff: list[JSON] = []
    if status == "COMPLETED":
        d = action_diff(stream, doc)
        for s in d["state"]:
            diff.append(
                {
                    "kind": s["kind"],
                    "key": s["key"],
                    "leg_label": leg,
                    "source": s["source"] or "",
                    "replay": s["replay"] or "",
                }
            )
        # Only breaks whose source final status is known: KG-15 doesn't record it yet, and a row with an empty
        # source would read as "the source run had no status" (a fabricated diff). The replay side stays in the
        # KG-20 result document (`final.break_status`).
        src_bs = stream.break_status_final or {}
        for bid, st in sorted((d["break_status"] or {}).items()):
            if bid in src_bs and src_bs[bid] != st:
                diff.append({"kind": "BREAK_STATUS", "key": bid, "leg_label": leg, "source": src_bs[bid], "replay": st})
        job["diff"] = diff
    return job


__all__ = ["LIVE", "ModeError", "action_diff", "compare", "mode_of", "to_replay_job"]
