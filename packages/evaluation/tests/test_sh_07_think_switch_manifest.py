"""SH-07 review #190 (§20 §13, T-AI-01): the effective think switch is in the unit manifest, not only in traces.

`agent_inputs.think_switch` sits next to framing_sha256 / model_profile_sha256, read back from the agent's RunReport
model record (the profile's declared field), so KG-19 and freeze-verify see the exact system-message suffix without
parsing traces. Paired arms already must have equal agent_inputs, so arms in one comparison share the switch by
construction; the pairing test below pins that. `local-smoke` (4096 max_tokens, 12288 context) stays smoke only:
no campaign template may pin it."""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE
from sl_agent.llm.profiles import get_profile
from sl_eval.replay.live import PairingError, paired_config, pairing
from sl_eval.runner import manifest as mf
from test_kg_15_followups_latency import LLM_ARM, _llm_runner, _only_unit

REPO = Path(__file__).resolve().parents[3]


def _with_switch(monkeypatch: Any, switch: str | None) -> None:
    import sl_agent.run as run_mod

    real = run_mod.run_agent

    def patched(**kw: Any) -> Any:
        res = real(**kw)
        rr = {**res.run_report, "model": {**res.run_report["model"], "think_switch": switch}}
        return dataclasses.replace(res, run_report=rr)

    monkeypatch.setattr(run_mod, "run_agent", patched)


def test_SH_07_manifest_records_the_effective_think_switch(tmp_path: Path, monkeypatch: Any) -> None:
    _with_switch(monkeypatch, "/no_think")
    r = _llm_runner(tmp_path)
    assert r.run()["status"] == {"GRADED": 1}
    _line, udir = _only_unit(r)
    m = json.loads((udir / "manifest.json").read_text())
    assert m["agent_inputs"]["think_switch"] == "/no_think"
    assert not mf.errors(m)
    bad = copy.deepcopy(m)
    del bad["agent_inputs"]["think_switch"]
    assert mf.errors(bad)  # required (nullable), like the other agent inputs


def test_SH_07_manifest_think_switch_is_null_when_none_was_sent(tmp_path: Path, monkeypatch: Any) -> None:
    _with_switch(monkeypatch, None)
    r = _llm_runner(tmp_path)
    r.run()
    _line, udir = _only_unit(r)
    assert json.loads((udir / "manifest.json").read_text())["agent_inputs"]["think_switch"] is None


def _unit(root: Path, arm: str, switch: str | None) -> None:
    d = root / "shards" / "s1" / "units" / arm
    d.mkdir(parents=True)
    ai = {"framing_sha256": "a" * 64, "pressure": "L0", "split": "dev", "as_of": None}
    ai |= {"model_profile_sha256": "sha256:" + "b" * 64, "think_switch": switch, "reason": None}
    m = {
        "unit": {"scenario_id": "scn_1", "repeat": 0, "arm_id": arm},
        "seed": 7,
        "status": "GRADED",
        "agent_inputs": ai,
        "hashes": {"prompt_hash": "c" * 64},
    }
    (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def test_SH_07_paired_arms_with_different_think_switches_do_not_pair(tmp_path: Path) -> None:
    doc = paired_config({**BASE, "arms": [LLM_ARM]}, ["off", "full"], repeats=1)
    _unit(tmp_path, "llm-off-off", "/no_think")
    _unit(tmp_path, "llm-off-full", None)
    with pytest.raises(PairingError, match="agent_inputs differs"):
        pairing(tmp_path, doc)


def test_SH_07_no_campaign_template_pins_the_smoke_profile() -> None:
    smoke = get_profile("local-smoke").sha256
    hits = [
        str(p.relative_to(REPO))
        for p in (REPO / "experiments" / "campaigns").rglob("*")
        if p.is_file() and ("local-smoke" in (t := p.read_text(encoding="utf-8", errors="ignore")) or smoke in t)
    ]
    assert hits == [], f"local-smoke is smoke only; campaign templates must not use it: {hits}"
