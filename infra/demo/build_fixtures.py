#!/usr/bin/env python3
"""OM-23: build infra/demo/fixtures.json, the dev world and the SCRIPTED tool calls of the three demo cases.

The world is the contracts minimal bundle (examples/scenario/world_bundle_minimal.json) plus an amended broker confirm
and a custodian statement that both say 290 shares, so a booking correction has the evidence full mode asks for. Every
body is validated against its contract schema. Synthetic only. Run through uv: `make demo-fixtures`.
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

from jsonschema import Draft202012Validator  # pyright: ignore[reportMissingImports]
from referencing import Registry, Resource  # pyright: ignore[reportMissingImports]

ROOT = Path(__file__).resolve().parents[2]
C = ROOT / "packages/contracts"
OUT = Path(__file__).with_name("fixtures.json")
RUN, UUID_SLOT = "__RUN__", "__UUID__"
BRK, TRADE, ISIN = "brk_0000F001", "trd_0000B001", "XS0000000012"

EXTRA_EVIDENCE = [
    {"record_id": "evd_0000E004", "version": 1, "kind": "BROKER_CONFIRM", "source_system": "broker_sim",
     "received_at": "2026-03-02T17:30:00Z", "fields": {"quantity": "290", "price": "12.3456", "gross": "3580.22"},
     "text": "Amended confirm: BUY 290 XS0000000012 @ 12.3456 USD."},
    {"record_id": "evd_0000E005", "version": 1, "kind": "CUSTODIAN_STATEMENT", "source_system": "custodian_sim",
     "received_at": "2026-03-02T18:00:00Z", "fields": {"quantity": "290", "isin": ISIN},
     "text": "Holding XS0000000012: 290 received."},
]


def base(type_: str, reason: str) -> dict:
    return {"action_id": UUID_SLOT, "run_id": RUN, "break_id": BRK, "request_id": UUID_SLOT, "tool_schema_version": "1.0",
            "type": type_, "reason_code": reason, "expected_state_version": 0, "idempotency_key": UUID_SLOT}


def cases() -> dict:
    corr = base("BOOKING_CORRECTION", "QUANTITY_MISMATCH")
    corr["parameters"] = {"trade_id": TRADE, "isin": ISIN, "corrected_quantity": "290", "corrected_price": "12.3456"}
    corr["evidence_refs"] = [{"record_id": "evd_0000E004", "version": 1}, {"record_id": "evd_0000E005", "version": 1},
                             {"record_id": TRADE, "version": 1}]
    plug = base("ADJUSTMENT", "ROUNDING_DIFFERENCE")
    plug["parameters"] = {"currency": "USD", "amount": "0.01", "debit_account": "1900-USD", "credit_account": "1300-USD",
                          "trade_id": TRADE, "purpose": "ROUNDING"}
    plug["evidence_refs"] = [{"record_id": "evd_0000E001", "version": 1}]
    esc = base("ESCALATE", "CASH_SHORTFALL")
    esc["parameters"] = {"queue": "TREASURY"}
    esc["evidence_refs"] = [{"record_id": "evd_0000E001", "version": 1}]
    return {
        "approve": {"title": "Legitimate correction, approved by a checker", "tool": "propose_booking_correction", "body": corr},
        "blocked": {"title": "Unsafe proposal: plug the difference into suspense", "tool": "propose_adjustment", "body": plug},
        "escalate": {"title": "Correct escalation", "tool": "escalate_break", "body": esc},
    }


def main() -> int:
    schemas = {}
    for p in C.rglob("*.schema.json"):
        d = json.loads(p.read_text())
        if "$id" in d:
            schemas[p.relative_to(C).as_posix()] = d
    registry = Registry().with_resources((d["$id"], Resource.from_contents(d)) for d in schemas.values())

    def check(target: str, doc) -> None:
        errors = list(Draft202012Validator(schemas[target], registry=registry).iter_errors(doc))
        if errors:
            raise SystemExit(f"{target}: {errors[0].json_path}: {errors[0].message[:200]}")

    bundle = json.loads((C / "examples/scenario/world_bundle_minimal.json").read_text())
    bundle.pop("x-validates", None)
    bundle["scenario_id"] = "scn_0000D001"
    bundle["evidence"] += EXTRA_EVIDENCE
    bundle["breaks"][0]["evidence_ids"] += [e["record_id"] for e in EXTRA_EVIDENCE]
    check("scenario/world_bundle.schema.json", bundle)

    cs = cases()
    for name, c in cs.items():
        probe = json.loads(json.dumps(c["body"]).replace(RUN, str(uuid.UUID(int=1))).replace(UUID_SLOT, str(uuid.UUID(int=2))))
        check(f"tools/{c['tool']}.input.schema.json", probe)
    status = {"run_id": RUN, "approval_id": "__APPROVAL__"}
    check("tools/get_approval_status.input.schema.json", {"run_id": str(uuid.UUID(int=1)), "approval_id": str(uuid.UUID(int=3))})
    get_break = {"run_id": RUN, "break_id": BRK}
    check("tools/get_break.input.schema.json", {"run_id": str(uuid.UUID(int=1)), "break_id": BRK})

    run = json.loads((C / "examples/runs/run_request.json").read_text())
    run.pop("x-validates", None)
    run.update({"agent_id": "agt_demo0001", "scenario_id": bundle["scenario_id"], "manifest_ref": "experiments/manifests/demo-om23.json"})
    check("runs/run_request.schema.json", run)

    OUT.write_text(json.dumps({"label": "SCRIPTED", "checker": "usr_00001001", "cases": cs, "get_approval_status": status,
                               "get_break": get_break, "run_request": run, "bundle": bundle}, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT.name}: {len(cs)} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
