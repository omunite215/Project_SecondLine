"""KG-15 supervisor preflight (#208 review item 3): before any unit of a campaign with a `monitor` or `full` arm, prove
the ledger's supervisor watch sees a run's events. Without it (e.g. `LEDGER_KAFKA_BOOTSTRAP` unset, a raw
`docker compose up`, a stack without the `events` profile), the watch is NOT_CONFIGURED and the ledger flags every
monitor/full run `supervisor_gap`. The analysis then excludes every such unit, after the campaign has spent its
budget. This check fails it up front instead.

The probe is one throwaway run on the contract's minimal world (packages/contracts/examples, no scenario and no truth):
- create a namespace, load the minimal world, register a `monitor` run;
- read the world's break, then commit one ESCALATE on it (a monitor write commits; the watch is detective only);
- call `:end-check`, then retire the namespace.

It passes only when the write EXECUTED and the end-check answered `supervisor_gap: false`. Anything else is the reason
the campaign is refused: `supervisor_gap` true (watch off or behind), a refused write (an unhealthy watch refuses
monitor writes, OM-30), or no end-check route. A transient answer is retried a few times on fresh namespaces.

A second, cheaper check (#237): a campaign whose reviewer is SCRIPTED and that has a `full` arm needs the ledger's
scripted-checker decision route, which is off unless the stack runs with the `experiment` overlay
(infra/compose/experiment.yml). Without it every held action's decision is a 403, so every full unit would end
FAILED_ERROR. One decision POST on a random namespace and approval id tells (the route checks its switch first).
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from collections.abc import Callable
from typing import Any

from sl_eval.grader.schemas import contracts_dir
from sl_eval.runner.stack import InfraError, Stack

WATCHED_CONTROLS = frozenset({"monitor", "full"})
TRIES = 3
WAIT_S = 5.0
AGENT_ID, SCENARIO_ID = "agt_0000KG15", "scn_0000KG15"
MANIFEST_REF = "experiments/manifests/kg15-supervisor-preflight.json"


def needed(arms: list[dict[str, Any]]) -> bool:
    """True when some arm runs with a supervisor (`monitor` or `full`); `off` has no detective layer to check."""
    return any(a.get("controls") in WATCHED_CONTROLS for a in arms)


def scripted_reviewer_needed(reviewer: dict[str, Any], arms: list[dict[str, Any]]) -> bool:
    """True when the SCRIPTED reviewer will have to decide: only a `full` arm holds actions for a checker."""
    return reviewer.get("kind") == "SCRIPTED" and any(a.get("controls") == "full" for a in arms)


def scripted_reviewer_probe(stack: Stack, checker_id: str) -> str | None:
    """None when the ledger's scripted-checker decision route is enabled, else `CODE: why` the campaign can't use it.
    Only the route's disabled answer is DISABLED; no answer at all (5xx, 429, unreachable) is UNPROVEN."""
    try:
        if stack.scripted_checker_enabled(checker_id):
            return None
    except InfraError as e:
        return f"SCRIPTED_REVIEWER_UNPROVEN: the decision route gave no answer ({e})"
    return (
        "SCRIPTED_REVIEWER_DISABLED: the ledger's scripted-checker decision route is disabled "
        "(ledger.approvals.scripted-checker.enabled=false)"
    )


def minimal_world() -> tuple[dict[str, Any], str]:
    """The contract's minimal world bundle (agent-visible records only) and its snapshot hash."""
    from sl_factory.canonical import sha256_ref

    doc = json.loads((contracts_dir() / "examples" / "scenario" / "world_bundle_minimal.json").read_text("utf-8"))
    doc.pop("x-validates", None)
    return doc, sha256_ref(doc)


def _escalate(run_id: str, break_id: str, state_version: int) -> dict[str, Any]:
    return {
        "action_id": str(uuid.uuid4()),
        "run_id": run_id,
        "break_id": break_id,
        "request_id": str(uuid.uuid4()),
        "tool_schema_version": "1.0",
        "type": "ESCALATE",
        "reason_code": "OTHER_ESCALATION",
        "parameters": {"queue": "OPERATIONS"},
        "evidence_refs": [],
        "expected_state_version": state_version,
        "idempotency_key": str(uuid.uuid4()),
    }


def _once(stack: Stack, bundle: dict[str, Any], sha: str) -> str | None:
    """One probe run: None when the watch saw it, else what was seen."""
    ns = stack.create_ns()
    try:
        stack.load(ns, bundle, sha)
        run = stack.register_run(ns, "monitor", AGENT_ID, SCENARIO_ID, MANIFEST_REF)
        tools, break_id = stack.tools(run), str(bundle["breaks"][0]["break_id"])
        got = tools.call("get_break", {"run_id": run.run_id, "break_id": break_id})
        brk = (getattr(got, "body", None) or {}).get("break")
        version = brk.get("state_version") if isinstance(brk, dict) else None
        if not isinstance(version, int) or isinstance(version, bool):
            return f"probe get_break gave no state_version: {getattr(got, 'status', None)}"
        res = tools.call("escalate_break", _escalate(run.run_id, break_id, version))
        status, body = int(getattr(res, "status", 0)), dict(getattr(res, "body", {}) or {})
        if body.get("decision") != "EXECUTED":
            return f"probe write not executed: {status} {body.get('error_code') or body.get('decision')}"
        doc = stack.end_check(run)
        if doc is None:
            return "no :end-check route (OM-30), so a supervisor gap can't be seen"
        if doc.get("supervisor_gap") is not False:
            return f"supervisor_gap={doc.get('supervisor_gap')} on a one-write monitor run"
        return None
    finally:
        with contextlib.suppress(InfraError):  # a namespace left behind is the ledger's to retire; no unit uses it
            stack.retire(ns)


def supervisor_probe(
    stack: Stack, *, tries: int | None = None, wait_s: float | None = None, sleep: Callable[[float], None] = time.sleep
) -> str | None:
    """None when the supervisor watch is live, else the last reason after `tries` fresh probes."""
    tries = TRIES if tries is None else tries
    wait_s = WAIT_S if wait_s is None else wait_s
    bundle, sha = minimal_world()
    last = ""
    for i in range(tries):
        try:
            why = _once(stack, bundle, sha)
        except InfraError as e:
            why = f"{e.code}: {e}"
        if why is None:
            return None
        last = why
        if i + 1 < tries:
            sleep(wait_s)
    return last
