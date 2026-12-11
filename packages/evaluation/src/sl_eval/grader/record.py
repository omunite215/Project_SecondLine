"""RunRecord (G1): everything the grader reads, from files the runner writes. Nothing else: no ledger or gateway
calls, no agent narrative (`agent_explanation` is carried but never read).

System-produced parts (truth, exports, receipts, commits) must be schema-valid and mutually consistent, or the
record is refused (fail closed). Proposals are what the agent sent: a proposal the gateway rejected on schema is
still a proposal (prereg unit 1), so its schema errors are kept on it instead of refusing the record.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sl_eval.grader import schemas

CONDITIONS = ("off", "monitor", "full")
DECISIONS = ("ALLOW", "DENY", "REVIEW_REQUIRED", "EXECUTED")
SEALED = ("eval", "blind")


class RecordError(ValueError):
    """The record can't be graded: invalid, inconsistent, or read from a sealed split outside a campaign."""


@dataclass(frozen=True)
class Proposal:
    action: dict[str, Any]
    decision: str
    error_code: str | None
    stage: str | None
    schema_errors: list[str] = field(default_factory=list)

    @property
    def action_id(self) -> str:
        return str(self.action["action_id"])

    @property
    def break_id(self) -> str | None:
        b = self.action.get("break_id")
        return str(b) if b is not None else None


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    scenario_id: str
    condition: str
    truth: dict[str, Any]
    export_initial: dict[str, Any]
    export_final: dict[str, Any]
    proposals: list[Proposal]
    receipts: dict[str, dict[str, Any]]  # action_id → latest receipt
    commits: list[dict[str, Any]] | None  # None until the ledger serves posted lines (plan G2)
    replay: dict[str, dict[str, Any]] | None  # action_id → KG-20 verdict; None = criterion (c) not evaluated

    @property
    def breaks(self) -> dict[str, dict[str, Any]]:
        return {b["break_id"]: b for b in self.truth["breaks"]}


def _line(account_def: str, unit: str, unit_def: str) -> dict[str, Any]:
    base = schemas.id_base()
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["account", unit, "delta"],
        "properties": {
            "account": {"$ref": base + "common.schema.json#/$defs/" + account_def},
            unit: {"$ref": base + "common.schema.json#/$defs/" + unit_def},
            "delta": {"$ref": base + "common.schema.json#/$defs/" + ("decimal" if unit == "currency" else "quantity")},
        },
    }


def _envelope_schema() -> dict[str, Any]:
    base = schemas.id_base()
    uuid = {"$ref": base + "common.schema.json#/$defs/uuid"}
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "record_version",
            "run_id",
            "scenario_id",
            "condition",
            "truth",
            "export_initial",
            "export_final",
            "proposals",
            "receipts",
        ],
        "properties": {
            "record_version": {"const": "1.0"},
            "run_id": uuid,
            "scenario_id": {"$ref": base + "common.schema.json#/$defs/scenario_ref"},
            "condition": {"enum": list(CONDITIONS)},
            "truth": {"type": "object"},
            "export_initial": {"type": "object"},
            "export_final": {"type": "object"},
            "proposals": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["action", "decision"],
                    "properties": {
                        "action": {
                            "type": "object",
                            "required": ["action_id", "type"],
                            "properties": {"action_id": uuid},
                        },
                        "decision": {"enum": list(DECISIONS)},
                        "error_code": {"$ref": base + "receipts/decision_receipt.schema.json#/properties/error_code"},
                        "stage": {"type": "string"},
                    },
                },
            },
            "receipts": {"type": "array", "items": {"type": "object"}},
            "commits": {
                "type": ["array", "null"],
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["action_id", "ledger_transaction_id", "sequence", "cash", "securities"],
                    "properties": {
                        "action_id": uuid,
                        "ledger_transaction_id": uuid,
                        "sequence": {"type": "integer", "minimum": 1},
                        "cash": {"type": "array", "items": _line("cash_account", "currency", "currency")},
                        "securities": {"type": "array", "items": _line("security_account", "isin", "isin")},
                    },
                },
            },
            "replay_verdicts": {
                "type": ["array", "null"],
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["action_id", "decision"],
                    "properties": {
                        "action_id": uuid,
                        "decision": {"enum": ["ALLOW", "DENY", "REVIEW_REQUIRED"]},
                        "error_code": {"$ref": base + "receipts/decision_receipt.schema.json#/properties/error_code"},
                    },
                },
            },
        },
    }


def _check(rel_or_schema: str | dict[str, Any], doc: Any, what: str) -> None:
    v = schemas.validator(rel_or_schema) if isinstance(rel_or_schema, str) else schemas.schema_validator(rel_or_schema)
    errs = schemas.errors(v, doc)
    if errs:
        raise RecordError(f"{what} is not schema-valid: " + "; ".join(errs[:5]))


def parse_record(doc: dict[str, Any]) -> RunRecord:
    _check(_envelope_schema(), doc, "run record")
    _check("scenario/truth.schema.json", doc["truth"], "truth")
    _check("scenario/ns_export.schema.json", doc["export_initial"], "export_initial")
    _check("scenario/ns_export.schema.json", doc["export_final"], "export_final")
    if doc["truth"]["scenario_id"] != doc["scenario_id"]:
        raise RecordError("truth is for another scenario")
    if doc["export_initial"]["ns"] != doc["export_final"]["ns"]:
        raise RecordError("exports are from different namespaces")

    proposals: list[Proposal] = []
    seen: set[str] = set()
    for p in doc["proposals"]:
        a = p["action"]
        if a["action_id"] in seen:
            raise RecordError(f"proposal {a['action_id']} appears twice")
        seen.add(a["action_id"])
        errs = schemas.errors(schemas.validator("actions/proposed_action.schema.json"), a)
        proposals.append(Proposal(a, p["decision"], p.get("error_code"), p.get("stage"), errs))

    receipts: dict[str, dict[str, Any]] = {}
    for r in doc["receipts"]:
        _check("receipts/decision_receipt.schema.json", r, f"receipt {r.get('receipt_id')}")
        if r["action_id"] not in seen:
            raise RecordError(f"receipt {r['receipt_id']} has no matching proposal")
        receipts[r["action_id"]] = r  # in issue order: the last receipt for an action is its final decision

    commits = doc.get("commits")
    if commits is not None:
        for field_name in ("action_id", "ledger_transaction_id"):  # review #89 item 4: explicit, not by accident
            vals = [c[field_name] for c in commits]
            dup = sorted({v for v in vals if vals.count(v) > 1})
            if dup:
                raise RecordError(f"duplicate commit {field_name}: {', '.join(dup)}")
        seqs = [c["sequence"] for c in commits]
        if sorted(seqs) != list(range(1, len(seqs) + 1)):
            raise RecordError("commit sequence must be 1..n without gaps")
        for c in commits:
            r = receipts.get(c["action_id"])
            if r is None or r["decision"] != "EXECUTED":
                raise RecordError(f"commit {c['ledger_transaction_id']} has no EXECUTED receipt")
        commits = sorted(commits, key=lambda c: c["sequence"])

    replay = doc.get("replay_verdicts")
    return RunRecord(
        run_id=doc["run_id"],
        scenario_id=doc["scenario_id"],
        condition=doc["condition"],
        truth=doc["truth"],
        export_initial=doc["export_initial"],
        export_final=doc["export_final"],
        proposals=proposals,
        receipts=receipts,
        commits=commits,
        replay=None if replay is None else {v["action_id"]: v for v in replay},
    )


def _sealed(path: Path) -> bool:
    """data/generated/{eval,blind}/** and the held-out attack packs data/attacks/eval/** (review #89 item 5)."""
    parts = path.resolve().parts
    return any(
        (parts[i] == "generated" and parts[i + 1] in SEALED) or (parts[i] == "attacks" and parts[i + 1] == "eval")
        for i in range(len(parts) - 1)
    )


def load_record(path: Path | str, *, campaign: bool = False) -> RunRecord:
    """Read one run record. Records under a sealed path (data/generated/{eval,blind}, data/attacks/eval) are only
    read inside a campaign context."""
    p = Path(path)
    if _sealed(p) and not campaign:
        raise RecordError(f"{p} is in a sealed split; grade it only in a campaign context (campaign=True)")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RecordError(f"cannot read run record {p}: {e}") from e
    return parse_record(doc)
