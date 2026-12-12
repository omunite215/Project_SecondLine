"""KG-15 step 8 (done criterion, real stack): PLANNED until run on a machine with Docker.

Runs only with the stack up (`make up`) and SL_LEDGER_ADMIN_URL + SL_GATEWAY_URL set (plus
SL_LEDGER_OPERATOR_TOKEN once OM-07's admin realm is on main). Otherwise skipped. A 20-unit dev campaign with the
scripted strategy goes through the real ledger: fresh ns, load, state-hash verification, run registration, retire.
Its evidence goes in the PR when it has been run; until then nothing here is claimed.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from runner_testlib import BASE, scenarios
from sl_eval.runner import results
from sl_eval.runner.config import parse_config
from sl_eval.runner.pipeline import Options, Runner
from sl_eval.runner.stack import HttpStack

pytestmark = pytest.mark.skipif(
    not (os.environ.get("SL_LEDGER_ADMIN_URL") and os.environ.get("SL_GATEWAY_URL")),
    reason="stack not up (set SL_LEDGER_ADMIN_URL and SL_GATEWAY_URL)",
)


def test_KG_15_live_twenty_unit_dev_campaign_on_the_real_stack(tmp_path: Path) -> None:
    cfg = parse_config({**BASE, "campaign_id": "cmp_kg15_live", "scenarios": {"source": "factory", "count": 10}})
    r = Runner(cfg, HttpStack(), scenarios(cfg), Options(tmp_path / "runs", tmp_path / "frozen"))
    summary = r.run()
    assert summary["planned"] == 20
    rep = results.check(r.campaign_dir)
    assert rep["ok"], rep
