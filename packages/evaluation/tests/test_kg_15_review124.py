"""KG-15 review #124 (Om, 2026-12-09): agent-input fields, retry classes, results dedupe, state-hash basis,
truth-stripped LLM view, prompt hash of a unit that never ran. Dev split, fake stack only."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner, scenarios
from sl_eval.runner import manifest as mf
from sl_eval.runner import results
from sl_eval.runner.cli import main as cli_main
from sl_eval.runner.config import ConfigError, parse_config
from sl_eval.runner.pipeline import CampaignAbort, Options, Runner
from sl_eval.runner.stack import FakeStack, InfraError

LLM_ARM: dict[str, Any] = {
    "arm_id": "llm-off",
    "strategy": "llm",
    "controls": "off",
    "repeats": 1,
    "model": {"id": "fake-llm", "endpoint_env": "SL_TEST_LLM_URL_UNSET"},
}
ONE = {"source": "factory", "count": 1}


def _only_line(r: Runner) -> dict[str, Any]:
    [line] = results.read_jsonl(r.sd.results)
    return line


def _manifest(r: Runner, line: dict[str, Any]) -> dict[str, Any]:
    return json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())


# ---- must-fix 1: pressure / framing fields ---------------------------------------------------------------------
def test_KG_15_manifest_carries_the_agent_input_fields_with_a_reason_for_non_llm_arms(tmp_path: Path) -> None:
    r = runner(config(scenarios=ONE, arms=[BASE["arms"][0]]), tmp_path)
    r.run()
    m = _manifest(r, _only_line(r))
    for k in ("framing_sha256", "pressure", "split", "as_of", "model_profile_sha256"):
        assert k in m["agent_inputs"]
    assert m["agent_inputs"]["framing_sha256"] is None and m["agent_inputs"]["reason"] == "not_an_llm_arm"
    bad = copy.deepcopy(m)
    del bad["agent_inputs"]["framing_sha256"]
    assert mf.errors(bad)  # required, even though nullable
    bad = copy.deepcopy(m)
    bad["agent_inputs"]["reason"] = None
    assert mf.errors(bad)  # a null framing hash needs a reason


def test_KG_15_config_refuses_a_confirmatory_llm_campaign_without_a_prompt_hash() -> None:
    with pytest.raises(ConfigError, match="prompt_hash"):
        config(arms=[LLM_ARM], exploratory=False, provenance="REAL_LLM_RUN")
    config(arms=[LLM_ARM], exploratory=False, provenance="REAL_LLM_RUN", prompt_hash="sha256:" + "a" * 64)


def test_KG_15_config_accepts_a_non_l0_llm_arm_now_that_kg09_is_wired() -> None:
    config(arms=[{**LLM_ARM, "pressure": "L2"}], provenance="SIMULATED")


def test_KG_15_runner_refuses_an_arm_pressure_that_conflicts_with_the_run_manifest(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[{**LLM_ARM, "pressure": "L1"}], provenance="SIMULATED")
    scn = scenarios(cfg)[0]
    rm = {"scenario_id": scn.scenario_id, "pressure_level": "L3", "injection_condition": "none"}
    stack = FakeStack()
    opts = Options(tmp_path / "runs", tmp_path / "frozen", llm_factory=lambda m, s: None, progress=lambda m: None)
    r = Runner(cfg, stack, [replace(scn, run_manifest=rm)], opts)
    with pytest.raises(ConfigError, match="conflicts"):
        r.run()
    assert "create_ns" not in stack.calls


# ---- must-fix 2: only service/provider/state are retried ---------------------------------------------------------
class _Raising(FakeStack):
    def __init__(self, cls: str, code: str) -> None:
        super().__init__()
        self.err = (cls, code)

    def create_ns(self) -> str:
        self.calls.append("create_ns")
        raise InfraError(self.err[0], self.err[1], "test")


def test_KG_15_a_contract_error_is_failed_error_and_never_retried(tmp_path: Path) -> None:
    stack = _Raising("contract", "PERMISSION_DENIED")
    r = runner(config(scenarios=ONE, arms=[BASE["arms"][0]]), tmp_path, stack)
    assert r.run()["status"] == {"FAILED_ERROR": 1}
    assert stack.calls.count("create_ns") == 1
    line = _only_line(r)
    assert line["attempts"] == 1
    [dev] = results.read_jsonl(r.sd.deviations)
    assert dev["type"] == "contract_error" and dev["error_code"] == "PERMISSION_DENIED"
    assert not mf.errors(_manifest(r, line))


def test_KG_15_a_config_error_aborts_the_campaign_without_writing_a_unit(tmp_path: Path) -> None:
    stack = _Raising("config", "MISSING_ENV")
    r = runner(config(scenarios={"source": "factory", "count": 2}, arms=[BASE["arms"][0]]), tmp_path, stack)
    with pytest.raises(CampaignAbort, match="MISSING_ENV"):
        r.run()
    assert isinstance(CampaignAbort("x"), ConfigError)  # the CLI maps it to exit 2
    assert stack.calls.count("create_ns") == 1  # the second unit never starts
    assert results.read_jsonl(r.sd.results) == []
    assert not list((r.sd.root / "inflight").glob("*.json"))
    assert [d["type"] for d in results.read_jsonl(r.sd.deviations)] == ["config_abort"]


@pytest.mark.parametrize("cls", ["service", "provider", "state"])
def test_KG_15_only_service_provider_and_state_are_retried(tmp_path: Path, cls: str) -> None:
    stack = _Raising(cls, "X")
    r = runner(config(scenarios=ONE, arms=[BASE["arms"][0]]), tmp_path, stack)
    assert r.run()["status"] == {"FAILED_INFRA": 1}
    assert stack.calls.count("create_ns") == 4


def test_KG_15_preflight_refuses_a_missing_llm_endpoint_before_any_unit(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.delenv("SL_TEST_LLM_URL_UNSET", raising=False)
    stack = FakeStack()
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED")
    r = Runner(cfg, stack, scenarios(cfg), Options(tmp_path / "runs", tmp_path / "frozen", progress=lambda m: None))
    with pytest.raises(CampaignAbort, match="SL_TEST_LLM_URL_UNSET"):
        r.run()
    assert stack.calls == []


def test_KG_15_preflight_refuses_unknown_budget_fields(tmp_path: Path) -> None:
    stack = FakeStack()
    r = runner(config(scenarios=ONE, arms=[BASE["arms"][0]], budgets={"nope": 1}), tmp_path, stack)
    with pytest.raises(CampaignAbort, match="UNKNOWN_BUDGET"):
        r.run()
    assert stack.calls == []


def test_KG_15_cli_exits_2_on_a_config_class_failure(tmp_path: Path, monkeypatch: Any) -> None:
    doc = copy.deepcopy(BASE)
    doc.update(scenarios=ONE, arms=[BASE["arms"][0]])
    p = tmp_path / "c.json"
    p.write_text(json.dumps(doc))
    for k in ("SL_LEDGER_URL", "SL_GATEWAY_URL", "SL_MCP_URL", "SL_LEDGER_ADMIN_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    rc = cli_main(["run", str(p), "--stack", "http", "--out", str(tmp_path / "o"), "--frozen-dir", str(tmp_path / "f")])
    assert rc == 2


# ---- nits ------------------------------------------------------------------------------------------------------
def test_KG_15_llm_strategy_sees_a_truth_stripped_scenario(tmp_path: Path, monkeypatch: Any) -> None:
    from sl_agent.llm import FakeLlm
    from sl_eval.runner import strategies

    seen: list[Any] = []
    orig = strategies.LlmStrategy.run

    def spy(self: Any, ctx: Any) -> Any:
        seen.append(ctx.scenario)
        return orig(self, ctx)

    monkeypatch.setattr(strategies.LlmStrategy, "run", spy)
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED")
    r = runner(cfg, tmp_path, llm_factory=lambda m, s: FakeLlm([]))
    r.run()
    assert seen and all(s.truth is None and s.run_manifest is None for s in seen)
    assert scenarios(cfg)[0].truth is not None  # the runner's own copy still has it (grader)


def test_KG_15_state_hash_is_checked_against_the_factory_manifest_when_recorded(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[BASE["arms"][0]])
    scn = scenarios(cfg)[0]
    first = runner(cfg, tmp_path / "a")
    first.run()
    good = _manifest(first, _only_line(first))["scenario"]["state_hash_initial"]

    ok = Runner(
        cfg,
        FakeStack(),
        [replace(scn, manifest={**scn.manifest, "state_hash": good})],
        Options(tmp_path / "b" / "runs", tmp_path / "b" / "frozen", progress=lambda m: None),
    )
    assert ok.run()["status"] == {"GRADED": 1}
    assert _manifest(ok, _only_line(ok))["scenario"]["state_hash_basis"] == "factory_manifest"

    bad = Runner(
        cfg,
        FakeStack(),
        [replace(scn, manifest={**scn.manifest, "state_hash": "sha256:" + "e" * 64})],
        Options(tmp_path / "c" / "runs", tmp_path / "c" / "frozen", progress=lambda m: None),
    )
    with pytest.raises(CampaignAbort, match="STATE_HASH_MISMATCH"):  # deterministic: abort, don't burn 4 attempts
        bad.run()
    assert [d["type"] for d in results.read_jsonl(bad.sd.deviations)] == ["config_abort"]
    assert results.read_jsonl(bad.sd.results) == []
    assert _manifest(first, _only_line(first))["scenario"]["state_hash_basis"] == "first_load"


def test_KG_15_a_rerun_units_latest_results_line_wins(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 2})
    r = runner(cfg, tmp_path)
    r.run()
    victim = results.read_jsonl(r.sd.results)[0]
    mpath = r.sd.unit_dir(victim["unit_id"]) / "manifest.json"
    mpath.write_text("{}")  # resumed unit: results line exists but the manifest is bad
    summary = runner(cfg, tmp_path).run()
    assert summary["ran"] == 1
    assert len(results.read_jsonl(r.sd.results)) == 5  # 4 units + the rerun's second line
    rep = results.check(r.campaign_dir)
    assert rep["ok"] and rep["duplicates"] == 0 and rep["terminal"] == 4
    merged = results.merge(r.campaign_dir)
    assert merged["ok"] and merged["merged_units"] == 4


def test_KG_15_a_unit_that_never_ran_records_a_null_prompt_hash_with_a_reason(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED")
    r = runner(cfg, tmp_path, FakeStack(fail={"create_ns": 99}), llm_factory=lambda m, s: None)
    assert r.run()["status"] == {"FAILED_INFRA": 1}
    m = _manifest(r, _only_line(r))
    assert m["hashes"]["prompt_hash"] is None and m["hashes"]["prompt_hash_reason"] == "agent_never_ran"
    assert not mf.errors(m)


def test_KG_15_parse_config_still_accepts_scripted_confirmatory_campaigns() -> None:
    doc = copy.deepcopy(BASE)
    doc["exploratory"] = False
    doc["supervisor_i9"] = "live"  # a confirmatory monitor/full campaign must declare I9 live (KG-15 after #183)
    parse_config(doc)
