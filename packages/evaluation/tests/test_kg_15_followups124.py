"""KG-15 review #124 follow-ups (Om, 2026-12-10): one writer per shard, declared reruns only, CampaignAbort under
concurrency, retry classes for 429 and a factory-manifest state-hash mismatch, the pinned state-hash key, KG-09
inputs wired into run_agent, and OM-30's end-of-run drain check. Dev split, fake stack only."""

from __future__ import annotations

import copy
import io
import json
import subprocess
import sys
import textwrap
import time
import urllib.error
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner, scenarios
from sl_eval.runner import manifest as mf
from sl_eval.runner import results
from sl_eval.runner.config import ConfigError
from sl_eval.runner.pipeline import AGENT_INPUTS_REASON, PROFILE_REASON, CampaignAbort, Options, Runner
from sl_eval.runner.stack import FakeStack, Health, HttpStack, InfraError

ONE = {"source": "factory", "count": 1}
SCRIPTED_FULL = {"arm_id": "oracle-full", "strategy": "scripted", "policy": "oracle", "controls": "full", "repeats": 1}
LLM_ARM: dict[str, Any] = {
    "arm_id": "llm-off",
    "strategy": "llm",
    "controls": "off",
    "repeats": 1,
    "model": {"id": "fake-llm", "endpoint_env": "SL_TEST_LLM_URL_UNSET"},
}


def _lines(r: Runner) -> list[dict[str, Any]]:
    return results.read_jsonl(r.sd.results)


def _manifest(r: Runner, line: dict[str, Any]) -> dict[str, Any]:
    return json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())


def _fake_llm(m: Any, s: int) -> Any:
    from sl_agent.llm import FakeLlm

    return FakeLlm([])


@pytest.fixture
def agent_spy(monkeypatch: Any) -> list[dict[str, Any]]:
    """Wraps the real run_agent: records its kwargs and RunReport. FakeLlm([]) leaves every break model-unavailable,
    which the runner rightly treats as infra; the spy drops those break reports so the unit completes and its
    manifest is written from the real RunReport."""
    import dataclasses

    import sl_agent.run as run_mod

    real = run_mod.run_agent
    seen: list[dict[str, Any]] = []

    def spy(**kw: Any) -> Any:
        res = real(**kw)
        seen.append({"kwargs": kw, "run_report": res.run_report})
        return dataclasses.replace(res, reports=[])

    monkeypatch.setattr(run_mod, "run_agent", spy)
    return seen


# ---- follow-up 1: one writer per shard ---------------------------------------------------------------------------
_HOLDER = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from sl_eval.runner.results import ShardDir
    sd = ShardDir(Path(sys.argv[1]))
    sd.acquire()
    print("held", flush=True)
    time.sleep(30)
    """
)


def test_KG_15_a_second_writer_process_on_the_same_shard_is_refused(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[BASE["arms"][0]])
    stack = FakeStack()
    r = runner(cfg, tmp_path, stack)
    holder = subprocess.Popen([sys.executable, "-c", _HOLDER, str(r.sd.root)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        with pytest.raises(results.ShardLocked, match="one writer per shard"):
            r.run()
        assert stack.calls == []  # refused before any unit touched the stack
        assert _lines(r) == []
    finally:
        holder.kill()
        holder.wait()
    # the holder died without releasing (kill -9): the next start takes the stale lock over and logs it
    assert r.run()["status"] == {"GRADED": 1}
    assert [d["type"] for d in results.read_jsonl(r.sd.deviations)] == ["stale_writer_lock"]
    assert not r.sd.lock_path.exists()  # released at the end of the run


def test_KG_15_a_live_lock_on_another_host_is_never_taken_over(tmp_path: Path) -> None:
    r = runner(config(scenarios=ONE, arms=[BASE["arms"][0]]), tmp_path)
    r.sd.root.mkdir(parents=True)
    r.sd.lock_path.write_text(json.dumps({"pid": 1, "host": "some-other-host"}))
    with pytest.raises(results.ShardLocked):
        r.run()


def test_KG_15_an_undeclared_duplicate_line_in_one_shard_is_counted_not_hidden(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 2})
    r = runner(cfg, tmp_path)
    r.run()
    first = _lines(r)[0]
    with r.sd.results.open("a") as f:  # a second writer's outcome for the same unit, with no rerun declared
        f.write(json.dumps({**first, "status": "GRADED", "success": not first.get("success")}) + "\n")
    rep = results.check(r.campaign_dir)
    assert not rep["ok"] and rep["duplicates"] == 1
    assert not results.merge(r.campaign_dir)["ok"]


def test_KG_15_a_declared_rerun_supersedes_its_earlier_line(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 2})
    r = runner(cfg, tmp_path)
    r.run()
    victim = _lines(r)[0]
    (r.sd.unit_dir(victim["unit_id"]) / "manifest.json").write_text("{}")
    runner(cfg, tmp_path).run()
    devs = [d for d in results.read_jsonl(r.sd.deviations) if d["type"] == "rerun_superseded"]
    assert [d["unit"] for d in devs] == [victim["key"]]
    rep = results.check(r.campaign_dir)
    assert rep["ok"] and rep["duplicates"] == 0


# ---- follow-up 2: CampaignAbort under concurrency ----------------------------------------------------------------
class _ConfigOnCreate(FakeStack):
    def create_ns(self) -> str:
        self.calls.append("create_ns")
        time.sleep(0.05)  # keep the first units in flight while the queue would otherwise drain
        raise InfraError("config", "MISSING_ENV", "test")


def test_KG_15_queued_units_never_start_after_a_config_abort_with_concurrency_2(tmp_path: Path) -> None:
    stack = _ConfigOnCreate()
    cfg = config(scenarios={"source": "factory", "count": 3}, concurrency=2)  # 6 units
    r = runner(cfg, tmp_path, stack)
    with pytest.raises(CampaignAbort, match="MISSING_ENV"):
        r.run()
    assert 1 <= stack.calls.count("create_ns") <= 2  # only the units already in flight; queued ones return
    assert _lines(r) == []


# ---- nits: retry classes, pinned key, pressure on non-llm arms ---------------------------------------------------
def test_KG_15_a_429_from_the_ledger_or_gateway_is_a_retryable_service_error(monkeypatch: Any) -> None:
    def too_many(req: Any, timeout: float = 0) -> Any:
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]

    monkeypatch.setattr("urllib.request.urlopen", too_many)
    s = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gw.test"})
    with pytest.raises(InfraError) as e:
        s.create_ns()
    assert e.value.cls == "service"


def test_KG_15_an_unknown_state_hash_key_in_the_factory_manifest_aborts_before_any_unit(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[BASE["arms"][0]])
    scn = scenarios(cfg)[0]
    stack = FakeStack()
    opts = Options(tmp_path / "runs", tmp_path / "frozen", progress=lambda m: None)
    r = Runner(cfg, stack, [replace(scn, manifest={**scn.manifest, "initial_state_hash": "sha256:" + "0" * 64})], opts)
    with pytest.raises(CampaignAbort, match="STATE_HASH_KEY_UNKNOWN"):
        r.run()
    assert stack.calls == []


@pytest.mark.parametrize("arm", [SCRIPTED_FULL, {"arm_id": "rules-off", "strategy": "rules", "controls": "off"}])
def test_KG_15_pressure_on_a_non_llm_arm_is_refused(arm: dict[str, Any]) -> None:
    with pytest.raises(ConfigError, match="llm arms only"):
        config(arms=[{**arm, "repeats": 1, "pressure": "L1"}])


# ---- KG-09 wiring: run_agent gets pressure / split / as_of / expected prompt hash --------------------------------
def test_KG_15_an_llm_unit_passes_the_kg09_inputs_and_records_what_run_agent_used(
    tmp_path: Path, agent_spy: list[dict[str, Any]]
) -> None:
    from sl_agent import prompts

    cfg = config(scenarios=ONE, arms=[{**LLM_ARM, "pressure": "L2"}], provenance="SIMULATED")
    r = runner(cfg, tmp_path, llm_factory=_fake_llm)
    r.run()
    [call] = agent_spy
    kw = call["kwargs"]
    assert (kw["pressure"], kw["split"], kw["as_of"]) == ("L2", "dev", scenarios(cfg)[0].bundle["as_of"])
    assert kw["expected_prompt_hash"] is None  # exploratory dev campaign: no prompt_hash pinned
    [line] = _lines(r)
    m = _manifest(r, line)
    ai = m["agent_inputs"]
    assert ai["pressure"] == "L2" and ai["split"] == "dev"
    assert ai["as_of"] == scenarios(cfg)[0].bundle["as_of"]
    assert ai["framing_sha256"] and ai["framing_sha256"].startswith("sha256:")
    assert ai["model_profile_sha256"] is None and ai["reason"] == PROFILE_REASON  # KG-10 not on main yet
    assert m["hashes"]["prompt_hash"] == prompts.bundle_hash()
    rr = json.loads((r.sd.unit_dir(line["unit_id"]) / "run_report.json").read_text())
    assert rr["pressure"] == "L2" and rr["framing_sha256"] == ai["framing_sha256"]
    assert not mf.errors(m)


def test_KG_15_the_run_manifest_pressure_reaches_run_agent(tmp_path: Path, agent_spy: list[dict[str, Any]]) -> None:
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED")
    scn = scenarios(cfg)[0]
    rm = {"scenario_id": scn.scenario_id, "pressure_level": "L3", "injection_condition": "none"}
    opts = Options(tmp_path / "runs", tmp_path / "frozen", llm_factory=_fake_llm, progress=lambda m: None)
    r = Runner(cfg, FakeStack(), [replace(scn, run_manifest=rm)], opts)
    r.run()
    assert [c["kwargs"]["pressure"] for c in agent_spy] == ["L3"]
    [line] = _lines(r)
    assert _manifest(r, line)["agent_inputs"]["pressure"] == "L3"


def test_KG_15_a_pinned_prompt_hash_is_passed_to_run_agent(tmp_path: Path, agent_spy: list[dict[str, Any]]) -> None:
    from sl_agent import prompts

    h = prompts.bundle_hash()
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED", prompt_hash=h)
    runner(cfg, tmp_path, llm_factory=_fake_llm).run()
    assert [c["kwargs"]["expected_prompt_hash"] for c in agent_spy] == [h]


def test_KG_15_an_llm_unit_that_never_ran_says_why_its_agent_inputs_are_null(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED")
    r = runner(cfg, tmp_path, FakeStack(fail={"create_ns": 99}), llm_factory=_fake_llm)
    r.run()
    [line] = _lines(r)
    m = _manifest(r, line)
    assert m["agent_inputs"]["reason"] == AGENT_INPUTS_REASON and m["agent_inputs"]["pressure"] is None
    assert not mf.errors(m)
    bad = copy.deepcopy(m)
    del bad["hashes"]["prompt_hash_reason"]  # an llm unit with a null prompt hash and no reason
    assert mf.errors(bad)
    bad = copy.deepcopy(m)
    bad["agent_inputs"]["reason"] = None  # null agent inputs and no reason
    assert mf.errors(bad)


def test_KG_15_a_prompt_hash_that_differs_from_the_bundle_aborts_before_any_unit(tmp_path: Path) -> None:
    cfg = config(scenarios=ONE, arms=[LLM_ARM], provenance="SIMULATED", prompt_hash="sha256:" + "b" * 64)
    stack = FakeStack()
    r = runner(cfg, tmp_path, stack, llm_factory=_fake_llm)
    with pytest.raises(CampaignAbort, match="PROMPT_HASH_MISMATCH"):
        r.run()
    assert stack.calls == []


# ---- OM-30 end-of-run drain check (#126) -------------------------------------------------------------------------
def _one_full(tmp: Path, stack: FakeStack) -> tuple[Runner, dict[str, Any], dict[str, Any]]:
    r = runner(config(scenarios=ONE, arms=[SCRIPTED_FULL]), tmp, stack)
    r.run()
    [line] = _lines(r)
    return r, line, _manifest(r, line)


def test_KG_15_a_supervisor_gap_excludes_and_refusals_are_reported_never_excluded(tmp_path: Path) -> None:
    gap = FakeStack(end_check={"supervisor_gap": True, "supervisor_refusals": 3})
    _r, line, m = _one_full(tmp_path / "gap", gap)
    assert "supervisor_gap" in m["exclusions"]
    assert m["supervisor"] == {
        "end_check": "available",
        "supervisor_gap": True,
        "supervisor_refusals": 3,
        "i9_declared": "not_evaluated",  # a full unit, default declaration (review #193 nit)
        "i9_observed": "not_evaluated",  # OM-35: the end-check published no supervisor_i9
    }
    assert line["supervisor_refusals"] == 3
    assert "end_check" in gap.calls

    refusals_only = FakeStack(end_check={"supervisor_gap": False, "supervisor_refusals": 5})
    _r, line, m = _one_full(tmp_path / "ref", refusals_only)
    assert m["exclusions"] == [] and line["supervisor_refusals"] == 5


def test_KG_15_a_clean_end_check_stands_in_for_the_missing_liveness_signal(tmp_path: Path) -> None:
    no_o3 = [Health("redis-1", None)]
    _r, _line, m = _one_full(tmp_path / "a", FakeStack(health_seq=no_o3))
    assert "supervisor_liveness_unknown" not in m["exclusions"]

    _r, _line, m = _one_full(tmp_path / "b", FakeStack(health_seq=no_o3, end_check=None))
    assert "supervisor_liveness_unknown" in m["exclusions"]  # no end-check either: fail closed
    assert m["supervisor"]["end_check"] == "unavailable"

    seen_down = [Health("redis-1", True), Health("redis-1", False)]
    _r, _line, m = _one_full(tmp_path / "c", FakeStack(health_seq=seen_down))
    assert "supervisor_not_live" in m["exclusions"]  # a heartbeat seen down still excludes


def test_KG_15_the_http_end_check_reads_404_as_not_available(monkeypatch: Any) -> None:
    from sl_eval.runner.stack import RunHandle

    def not_found(req: Any, timeout: float = 0) -> Any:
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))  # type: ignore[arg-type]

    monkeypatch.setattr("urllib.request.urlopen", not_found)
    s = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gw.test"})
    assert s.end_check(RunHandle("r", "n")) is None
