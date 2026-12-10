"""KG-06 step 8 (card done criterion: "integration test against a real OM-04 export").

Runs only with the stack up: `make up PROFILES="core app"`, then SL_LEDGER_ADMIN_URL=http://127.0.0.1:<port>
(plus SL_LEDGER_OPERATOR_TOKEN once OM-07's admin realm is on main). Otherwise it is skipped.

Today it loads dev bundles into a real namespace, checks that the real `ns_export` is what the grader expects
(schema-valid, and equal to the reference book the golden drivers use), and grades a no-action run from real
exports. Posting scripted actions waits for OM-08's action endpoint, and per-action harm waits for posted lines
from the ledger (plan G2). Both are PLANNED.
"""

from __future__ import annotations

import json
import os
import urllib.request
from decimal import Decimal
from typing import Any

import pytest
from sl_eval.grader import grade, parse_record
from sl_eval.grader.book import CASH, SEC, balances
from sl_eval.scripted.drivers import initial_book
from sl_factory.generate import VARIANTS, generate_scenario

BASE = os.environ.get("SL_LEDGER_ADMIN_URL")
pytestmark = pytest.mark.skipif(not BASE, reason="ledger stack not up (set SL_LEDGER_ADMIN_URL)")
if BASE and not BASE.startswith(("http://", "https://")):
    raise ValueError("SL_LEDGER_ADMIN_URL must be an http(s) URL")


def _call(method: str, path: str, body: Any = None) -> Any:
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("SL_LEDGER_OPERATOR_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"{BASE}{path}", data=data, method=method, headers=headers)  # noqa: S310 - http(s) only
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 - checked above
        raw = r.read()
    return json.loads(raw) if raw else None


@pytest.mark.parametrize("break_type", list(VARIANTS))
def test_KG_06_real_export_matches_the_reference_book_and_grades(break_type: str) -> None:
    s = generate_scenario("dev", 4242, break_type=break_type)
    ns = _call("POST", "/admin/v1/ns")["ns"]
    try:
        _call("POST", f"/admin/v1/ns/{ns}:load", s.bundle)
        export = _call("GET", f"/admin/v1/ns/{ns}/export")
    finally:
        _call("DELETE", f"/admin/v1/ns/{ns}")
    real = {k: v for k, v in balances(export).items() if v != 0}
    cash, sec = initial_book(s.bundle)
    ref = {(CASH, a, a[-3:]): v for a, v in cash.items() if v != 0}
    ref |= {(SEC, a, i): Decimal(v) for (a, i), v in sec.items() if v != 0}
    assert real == ref  # the grader's arithmetic and the ledger agree on the starting state

    record = {
        "record_version": "1.0",
        "run_id": "00000000-0000-4000-8000-000000000001",
        "scenario_id": s.scenario_id,
        "condition": "off",
        "truth": s.truth,
        "export_initial": export,
        "export_final": export,
        "proposals": [],
        "receipts": [],
        "commits": [],
    }
    g = grade(parse_record(record))
    assert {b.category for b in g.breaks.values()} == {"UNRESOLVED"} and g.success is False
