#!/usr/bin/env python3
"""OM-19: build infra/k6/fixtures.json, the scripted tool-call mix the k6 load test replays.

It starts from the contracts examples (examples/tools/*.input.json), rewrites their ids to the records of the minimal
world bundle (examples/scenario/world_bundle_minimal.json) each namespace is loaded with, and validates every body
against its input schema. Run it through uv (pinned jsonschema): `make load-fixtures`. This is a SCRIPTED policy,
not a model: the numbers it produces measure the platform path, not agent behaviour.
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

# example id → minimal-bundle id (the bundle has one break, one trade, three evidence records, one instrument)
IDS = {"brk_0000AB12": "brk_0000F001", "trd_00004521": "trd_0000B001", "ev_00000017": "evd_0000E001",
       "XS0000000017": "XS0000000012",
       "ssi_0000US01": "cpt_0000H001"}  # read_reference_data: the bundle's counterparty (it has no SSI record)
# The minimal bundle has no FX rate; read_fx_snapshot needs one for the example's pair and date, or it is a 403.
FX_RATE = {"rate_id": "fxr_0000K001", "base": "EUR", "quote": "USD", "rate": "1.0850", "source": "synthetic",
           "as_of": "2026-03-02"}
PER_CALL_UUIDS = ("action_id", "request_id", "idempotency_key")

# One episode = the reads an investigator makes, then one escalation (all §10 tool names). get_action_status is
# left out until the gateway routes it (ToolRoutes: "pending OM-14"); an unrouted tool only measures a 503.
EPISODE = ["list_breaks", "get_break", "read_trade", "read_bookings", "read_custodian_statement", "read_evidence",
           "read_settlement_status", "read_positions", "read_fx_snapshot", "read_reference_data",
           "get_break", "read_evidence", "read_bookings", "read_custodian_statement",
           "escalate_break"]


def rewrite(v):
    if isinstance(v, dict):
        return {k: rewrite(x) for k, x in v.items()}
    if isinstance(v, list):
        return [rewrite(x) for x in v]
    return IDS.get(v, v) if isinstance(v, str) else v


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
            raise SystemExit(f"{target}: {errors[0].message[:200]}")

    bundle = json.loads((C / "examples/scenario/world_bundle_minimal.json").read_text())
    bundle.pop("x-validates", None)
    bundle["fx_rates"] = [FX_RATE]
    check("scenario/world_bundle.schema.json", bundle)

    tools = {}
    for name in sorted(set(EPISODE)):
        body = rewrite(json.loads((C / f"examples/tools/{name}.input.json").read_text()))
        body.pop("x-validates", None)
        body["run_id"] = str(uuid.UUID(int=1))
        for k in PER_CALL_UUIDS:
            if k in body:
                body[k] = str(uuid.UUID(int=2))
        if "expected_state_version" in body:
            body["expected_state_version"] = 0  # a freshly loaded break
        body.pop("agent_explanation", None)
        check(f"tools/{name}.input.schema.json", body)
        body["run_id"] = RUN
        for k in PER_CALL_UUIDS:
            if k in body:
                body[k] = UUID_SLOT
        tools[name] = body

    run = json.loads((C / "examples/runs/run_request.json").read_text())
    run.pop("x-validates", None)
    run["agent_id"], run["manifest_ref"] = "agt_load0001", "experiments/manifests/load-om19.json"
    check("runs/run_request.schema.json", run)

    OUT.write_text(json.dumps({"label": "SCRIPTED", "episode": EPISODE, "tools": tools, "run_request": run,
                               "bundle": bundle}, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(EPISODE)} calls per episode, {len(tools)} tools")
    return 0


if __name__ == "__main__":
    sys.exit(main())
