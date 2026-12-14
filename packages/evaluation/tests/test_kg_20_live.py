"""KG-20 step 6 (done criterion T-EVAL-03, real stack): PLANNED until run on a machine with the stack up.

Both modes on >= 3 dev scenarios against the real ledger/gateway, with verified hashes and outputs in separate
dirs. Needs `make up`, SL_LEDGER_ADMIN_URL + SL_GATEWAY_URL, and for state-changing action replay OM-08's action
route (#96) plus the decision-log export (O1). Otherwise skipped; nothing here is claimed until it has been run.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from runner_testlib import BASE, scenarios
from sl_eval.replay.action import action_replay
from sl_eval.replay.live import paired_config, pairing
from sl_eval.replay.stream import load_unit
from sl_eval.runner import results
from sl_eval.runner.config import parse_config
from sl_eval.runner.pipeline import Options, Runner
from sl_eval.runner.stack import HttpStack

pytestmark = pytest.mark.skipif(
    not (os.environ.get("SL_LEDGER_ADMIN_URL") and os.environ.get("SL_GATEWAY_URL")),
    reason="stack not up (set SL_LEDGER_ADMIN_URL and SL_GATEWAY_URL)",
)


def test_KG_20_S12_REQ_011_T_EVAL_03_live_both_modes_on_three_dev_scenarios(tmp_path: Path) -> None:
    """Paired live on 3 factory dev scenarios x {off, full} x 5, then one action replay per distinct scenario (review
    #198 M3: the first 3 units could all be one scenario). SL_KG20_EVIDENCE_DIR, when set, receives each replay's
    result JSON and the scenario list (dev only)."""
    base = {
        **BASE,
        "campaign_id": "cmp_kg20_live",
        "arms": [{"arm_id": "oracle", "strategy": "scripted", "policy": "oracle", "controls": "off", "repeats": 1}],
        "scenarios": {"source": "factory", "count": 3},
    }
    doc = paired_config(base, ["off", "full"], repeats=5)
    cfg = parse_config(doc)
    stack = HttpStack()
    r = Runner(cfg, stack, scenarios(cfg), Options(tmp_path / "replay" / "live", tmp_path / "frozen"))
    r.run()
    p = pairing(r.campaign_dir, doc)
    assert p["t_eval_03_size_met"] is True
    by_id = {s.scenario_id: s for s in scenarios(cfg)}
    first: dict[str, Path] = {}
    for line in results.read_jsonl(r.sd.results):
        unit = r.sd.unit_dir(line["unit_id"])
        sid = load_unit(unit).scenario_id
        first.setdefault(sid, unit)
    assert len(first) >= 3, f"action replay covers {len(first)} scenario(s), T-EVAL-03 needs >= 3"
    out = os.environ.get("SL_KG20_EVIDENCE_DIR")
    replays = []
    for sid, unit in sorted(first.items()):
        s = load_unit(unit)
        replays.append(action_replay(stack, by_id[sid], s, "full"))
    if out:
        d = Path(out)
        d.mkdir(parents=True, exist_ok=True)
        for res in replays:
            (d / f"action_{res['scenario_id']}.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
        summary = {
            "pairing": {k: p[k] for k in sorted(p) if k != "pairs"},
            "action_replays": [
                {
                    "replay_id": x["replay_id"],
                    "scenario_id": x["scenario_id"],
                    "initial_snapshot_hash": x["initial_snapshot_hash"],
                    "snapshot_verified": x["snapshot_verified"],
                    "status": x["status"],
                    "stream_source": x["source"]["stream_source"],
                    "source_controls": x["source"]["controls"],
                }
                for x in replays
            ],
        }
        (d / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    for res in replays:
        assert res["snapshot_verified"] is True and res["status"] == "COMPLETED", (res["scenario_id"], res.get("error"))
