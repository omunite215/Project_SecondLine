"""KG-15 follow-ups for KG-16/KG-19/KG-10 (stacked on #124): raw on-path samples persisted per unit (KG-19 H2(3)),
KG-16's live freeze check before any held-out campaign, and a pinned KG-10 model profile hash. Dev split, fake
stack only; held-out checks are exercised on the guard functions directly (no eval/blind data is read)."""

from __future__ import annotations

import copy
import io
import json
import types
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner, scenarios
from sl_eval.runner import collect, guard, results
from sl_eval.runner.config import ConfigError, parse_config
from sl_eval.runner.guard import FREEZE_PLANNED, HeldOutRefused, check_freeze, require_operator
from sl_eval.runner.pipeline import CampaignAbort
from sl_eval.runner.stack import FakeStack, RunHandle
from test_kg_15_runner import _escalate_llm

ONE = {"source": "factory", "count": 1}
PIN = "a" * 64
FROZEN = "sha256:" + "f" * 64
OTHER = "sha256:" + "0" * 64
LLM_ARM: dict[str, Any] = {
    "arm_id": "llm-off",
    "strategy": "llm",
    "controls": "off",
    "repeats": 1,
    "model": {"id": "fake-llm", "endpoint_env": "SL_TEST_LLM_URL_UNSET"},
}


def _only_unit(r: Any) -> tuple[dict[str, Any], Path]:
    [line] = results.read_jsonl(r.sd.results)
    return line, r.sd.unit_dir(line["unit_id"])


def _llm_runner(tmp: Path, stack: Any = None, arm: dict[str, Any] | None = None) -> Any:
    cfg = config(scenarios=ONE, arms=[arm or LLM_ARM], provenance="SIMULATED")
    scn = scenarios(cfg)[0]
    return runner(cfg, tmp, stack, llm_factory=lambda m, s: _escalate_llm(scn.bundle))


# ---- (1) raw on-path samples per unit (KG-19 H2(3)) --------------------------------------------------------------
def test_KG_15_raw_onpath_samples_are_persisted_per_unit_in_the_kg19_shape(tmp_path: Path) -> None:
    r = _llm_runner(tmp_path)
    assert r.run()["status"] == {"GRADED": 1}
    _line, udir = _only_unit(r)
    m = json.loads((udir / "manifest.json").read_text())
    doc = json.loads((udir / "onpath.json").read_text())
    assert isinstance(doc, list) and len(doc) == m["counters"]["onpath_samples"] > 0
    for s in doc:
        assert set(s) >= {"request_id", "onpath_ms", "write"}
        assert isinstance(s["onpath_ms"], str) and collect.MS_RE.match(s["onpath_ms"])  # exact #110 string
        float(s["onpath_ms"])  # the KG-19 loader's parse
    assert [s["request_id"] for s in doc] == sorted(s["request_id"] for s in doc)
    writes = [s for s in doc if s["write"]]
    assert [s["tool"] for s in writes] == ["escalate_break"]  # the one write; reads are write=False
    assert m["h2_3"] == {"complete": True, "reason": "complete"}


class _MalformedStack(FakeStack):
    def onpath_samples(self, run: RunHandle) -> list[dict[str, Any]] | None:
        out = super().onpath_samples(run)
        assert out
        out[0] = {**out[0], "onpath_ms": "1.5"}  # not the contract's 3-decimal string
        return out


def test_KG_15_a_malformed_onpath_sample_writes_no_file_and_fails_h2_3_closed(tmp_path: Path) -> None:
    r = _llm_runner(tmp_path, _MalformedStack())
    r.run()
    line, udir = _only_unit(r)
    assert line["status"] == "GRADED" and line["h2_3_complete"] is False
    assert not (udir / "onpath.json").exists()
    m = json.loads((udir / "manifest.json").read_text())
    assert m["h2_3"]["complete"] is False and m["h2_3"]["reason"].startswith("onpath_sample_malformed")


def test_KG_15_no_onpath_route_writes_no_samples_file(tmp_path: Path) -> None:
    r = _llm_runner(tmp_path, FakeStack(onpath=False))
    r.run()
    _line, udir = _only_unit(r)
    assert not (udir / "onpath.json").exists()


def test_KG_15_onpath_doc_rejects_numbers_and_missing_ids() -> None:
    assert collect.onpath_doc(None) == (None, "onpath_samples_unavailable")
    ok = {"request_id": "r1", "onpath_ms": "2.000", "tool": "get_break"}
    assert collect.onpath_doc([{**ok, "onpath_ms": 2.0}])[0] is None  # a float, never accepted
    assert collect.onpath_doc([{**ok, "request_id": ""}])[0] is None
    doc, why = collect.onpath_doc([ok])
    assert why is None and doc == [
        {"request_id": "r1", "onpath_ms": "2.000", "write": False, "tool": "get_break", "http_status": None}
    ]


# ---- (2) KG-16 live freeze check before any held-out campaign ------------------------------------------------------
def _eval_doc(arms: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    doc = copy.deepcopy(BASE)
    doc.update(split="eval", scenarios={"source": "dir", "dir": "data/generated/eval"})
    if arms is not None:
        doc["arms"] = arms
    return doc


def _api(drift: list[str] | None = None, expected: str = FROZEN, boom: bool = False) -> Any:
    def verify_live() -> list[str]:
        if boom:
            raise RuntimeError("no FREEZE.json")
        return drift or []

    mod = types.SimpleNamespace(verify_live=verify_live, expected_prompt_hash=lambda: expected)
    return lambda: mod


def test_KG_15_without_the_kg16_module_held_out_campaigns_are_refused() -> None:
    with pytest.raises(HeldOutRefused, match="PLANNED"):
        check_freeze(parse_config(_eval_doc()), api=lambda: None)
    assert "PLANNED" in FREEZE_PLANNED
    check_freeze(config(), api=lambda: None)  # dev campaigns are not gated


def test_KG_15_freeze_drift_or_a_failed_check_refuses_a_held_out_campaign() -> None:
    cfg = parse_config(_eval_doc())
    with pytest.raises(HeldOutRefused, match="differs from the frozen"):
        check_freeze(cfg, api=_api(drift=["analysis.sha256: frozen 'x', live 'y'"]))
    with pytest.raises(HeldOutRefused, match="live freeze check failed"):
        check_freeze(cfg, api=_api(boom=True))
    check_freeze(cfg, api=_api())  # scripted arms only, no drift: passes


def test_KG_15_an_llm_held_out_campaign_must_pin_the_frozen_prompt_hash() -> None:
    arm = {**LLM_ARM, "model": {**LLM_ARM["model"], "profile_sha256": PIN}}
    doc = {**_eval_doc([arm]), "exploratory": False, "prompt_hash": OTHER}
    with pytest.raises(HeldOutRefused, match="PROMPT_HASH_NOT_FROZEN"):
        check_freeze(parse_config(doc), api=_api())
    check_freeze(parse_config({**doc, "prompt_hash": FROZEN}), api=_api())


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_KG_15_require_operator_runs_the_freeze_check_before_the_tree_check(monkeypatch: Any) -> None:
    monkeypatch.setattr(guard, "check_prereg", lambda cfg: None)
    with pytest.raises(HeldOutRefused, match="PLANNED"):
        require_operator(
            parse_config(_eval_doc()),
            env={},
            stdin=_Tty(),
            ask=lambda _: "cmp_kg15_unit",
            git=lambda: {"dirty": False},
            freeze_api=lambda: None,
        )


# ---- (3) pinned KG-10 model profile hash ---------------------------------------------------------------------------
def test_KG_15_eval_llm_arms_must_pin_a_model_profile_hash() -> None:
    with pytest.raises(ConfigError, match="profile_sha256"):
        parse_config({**_eval_doc([LLM_ARM]), "exploratory": False, "prompt_hash": OTHER})


def test_KG_15_a_pinned_profile_the_agent_does_not_report_aborts_the_campaign(tmp_path: Path) -> None:
    arm = {**LLM_ARM, "model": {**LLM_ARM["model"], "profile_sha256": PIN}}
    r = _llm_runner(tmp_path, arm=arm)
    with pytest.raises(CampaignAbort, match="PROFILE_HASH_MISMATCH"):
        r.run()  # KG-10 not on this branch: the agent reports no profile, so a pin can never be met silently


def test_KG_15_a_pinned_profile_the_agent_reports_is_accepted(tmp_path: Path, monkeypatch: Any) -> None:
    import dataclasses

    import sl_agent.run as run_mod

    real = run_mod.run_agent

    def with_profile(**kw: Any) -> Any:
        res = real(**kw)
        rr = {**res.run_report, "model": {**res.run_report["model"], "profile_sha256": PIN}}
        return dataclasses.replace(res, run_report=rr)

    monkeypatch.setattr(run_mod, "run_agent", with_profile)
    arm = {**LLM_ARM, "model": {**LLM_ARM["model"], "profile_sha256": PIN}}
    r = _llm_runner(tmp_path, arm=arm)
    assert r.run()["status"] == {"GRADED": 1}
    _line, udir = _only_unit(r)
    m = json.loads((udir / "manifest.json").read_text())
    # SH-16: the agent reports bare hex; the manifest prefixes it like every other digest
    assert m["agent_inputs"]["model_profile_sha256"] == f"sha256:{PIN}"
    from sl_eval.runner import manifest as manifest_mod

    assert manifest_mod.errors(m) == []  # replay (KG-20) refuses a source manifest that fails its own schema
