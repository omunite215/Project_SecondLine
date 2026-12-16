"""KG-15 experiment runner (§14 §12 §18 · REQ-007 REQ-010 REQ-014 · T-EVAL-01 T-AI-03 · NFR-06 NFR-07 · MET-09).

Fake stack only (no Docker). Done criteria covered here: a 20-unit dev dry run resumes after a SIGKILL; a two-shard
run plus merge gives exactly the planned unit set; `check` passes on every manifest. The real-stack run is PLANNED
(test_kg_15_live.py skips without the stack).
"""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner, scenarios
from sl_eval.runner import collect, results
from sl_eval.runner import manifest as mf
from sl_eval.runner.cli import main as cli_main
from sl_eval.runner.config import ConfigError, canonical, freeze, parse_config
from sl_eval.runner.guard import HeldOutRefused, require_operator
from sl_eval.runner.scenarios import attack_of, from_dir, list_hash
from sl_eval.runner.stack import FakeStack, Health, InfraError, pending_approvals
from sl_eval.runner.strategies import TokenBucket, budgets_from
from sl_eval.runner.units import Shard, Unit, expand, ordered, unit_seed

REPO = Path(__file__).resolve().parents[3]


# ---- config, hash, freeze (E2, E3) -------------------------------------------------------------------------
def test_KG_15_config_hash_is_stable_and_order_independent() -> None:
    a = config()
    doc = dict(reversed(list(BASE.items())))
    assert parse_config(doc).config_hash == a.config_hash
    assert config(seed=1516).config_hash != a.config_hash


def test_KG_15_config_refuses_floats_bad_schema_and_duplicate_arms() -> None:
    with pytest.raises(ConfigError):
        canonical({"x": 0.1})
    with pytest.raises(ConfigError, match="schema-valid"):
        config(seed=-1)
    with pytest.raises(ConfigError, match="schema-valid"):
        config(arms=[{"arm_id": "a", "strategy": "llm", "controls": "off", "repeats": 1}])  # llm needs a model
    with pytest.raises(ConfigError, match="unique"):
        config(arms=[BASE["arms"][0], BASE["arms"][0]])


def test_KG_15_factory_generation_is_dev_only() -> None:
    with pytest.raises(ConfigError, match="dev only"):
        config(split="eval")


def test_KG_15_freeze_refuses_a_changed_config(tmp_path: Path) -> None:
    cfg = config()
    freeze(cfg, tmp_path / "c", tmp_path / "f", ["k1"])
    freeze(cfg, tmp_path / "c", tmp_path / "f", ["k1"])  # same config: fine (resume)
    changed = config(title="changed after start")
    assert changed.campaign_id == cfg.campaign_id
    with pytest.raises(ConfigError, match="frozen"):
        freeze(changed, tmp_path / "c", tmp_path / "f", ["k1"])
    with pytest.raises(ConfigError, match="planned unit set"):
        freeze(cfg, tmp_path / "c", tmp_path / "f", ["k1", "k2"])
    frozen = json.loads((tmp_path / "f" / f"{cfg.campaign_id}.json").read_text())
    assert parse_config(frozen).config_hash == cfg.config_hash


def test_KG_15_runner_refuses_restart_with_a_changed_config(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 1})
    runner(cfg, tmp_path).run()
    with pytest.raises(ConfigError, match="frozen"):
        runner(config(scenarios={"source": "factory", "count": 1}, title="edited"), tmp_path).run()


# ---- units, seeds, order, shards (E4, E13) ------------------------------------------------------------------
def test_KG_15_seed_is_independent_of_the_arm_so_arms_pair_by_scenario() -> None:
    cfg = config(scenarios={"source": "factory", "count": 3})
    units = expand(cfg.campaign_id, cfg.arms, [(i, f"scn_{i:012d}") for i in range(3)])
    by_scn: dict[tuple[str, int], set[int]] = {}
    for u in units:
        by_scn.setdefault((u.scenario_id, u.repeat), set()).add(unit_seed(cfg.seed, u.scenario_id, u.repeat))
    assert all(len(s) == 1 for s in by_scn.values())
    assert unit_seed(1, "scn_a", 0) != unit_seed(1, "scn_a", 1) != unit_seed(2, "scn_a", 0)


def test_KG_15_unit_ids_are_stable_and_keys_unique() -> None:
    u = Unit("cmp_x", "arm", "scn_abcdefgh", 0, 0)
    assert u.unit_id == Unit("cmp_x", "arm", "scn_abcdefgh", 0, 0).unit_id
    with pytest.raises(ValueError, match="duplicate"):
        expand("cmp_x", [{"arm_id": "a", "repeats": 1}], [(0, "scn_a"), (1, "scn_a")])


def test_KG_15_order_is_seeded_and_not_grouped_by_arm() -> None:
    arms: list[dict[str, object]] = [{"arm_id": a, "repeats": 2} for a in ("a", "b", "c")]
    units = expand("cmp_x", arms, [(i, f"scn_{i:08d}") for i in range(10)])
    o1, o2 = ordered(units, 1), ordered(units, 1)
    assert o1 == o2 and ordered(units, 2) != o1
    first_half = {u.arm_id for u in o1[: len(o1) // 2]}
    assert first_half == {"a", "b", "c"}


def test_KG_15_shards_partition_by_scenario() -> None:
    arms: list[dict[str, object]] = [{"arm_id": a, "repeats": 2} for a in ("a", "b")]
    units = expand("cmp_x", arms, [(i, f"scn_{i:08d}") for i in range(40)])
    s1, s2 = Shard.parse("1/2").select(units), Shard.parse("2/2").select(units)
    assert {u.key for u in s1} | {u.key for u in s2} == {u.key for u in units}
    assert not {u.key for u in s1} & {u.key for u in s2}
    assert not {u.scenario_id for u in s1} & {u.scenario_id for u in s2}  # paired arms share a machine
    assert s1 and s2
    for bad in ("0/2", "3/2", "x", "1-2"):
        with pytest.raises(ValueError):
            Shard.parse(bad)


# ---- pipeline on the fake stack (E5-E8, E15) -----------------------------------------------------------------
def test_KG_15_scripted_campaign_grades_every_unit_with_a_complete_manifest(tmp_path: Path) -> None:
    cfg = config()
    r = runner(cfg, tmp_path)
    summary = r.run()
    assert summary == {"planned": 10, "previously_done": 0, "ran": 10, "status": {"GRADED": 10}}
    rep = results.check(r.campaign_dir)
    assert rep["ok"] and rep["terminal"] == 10 and rep["invalid_manifests"] == 0
    lines = results.read_jsonl(r.sd.results)
    oracle = [x for x in lines if x["arm_id"] == "oracle-off"]
    assert all(x["success"] for x in oracle)  # the oracle driver is correct by construction (KG-06 golden)
    for line in lines:
        udir = r.sd.unit_dir(line["unit_id"])
        m, errs = mf.load_valid(udir / "manifest.json")
        assert m is not None, errs
        assert (udir / "grade.json").is_file() and (udir / "record.json").is_file()
        assert m["config_hash"] == cfg.config_hash and m["scenario"]["snapshot_hash"].startswith("sha256:")
        assert m["hashes"]["tool_schema_hash"].startswith("sha256:") and m["hashes"]["contracts_version"]
        assert m["strategy"]["code_hash"].startswith("sha256:") and m["git"]["sha"]
        assert m["seed"] == unit_seed(cfg.seed, m["unit"]["scenario_id"], m["unit"]["repeat"])
        assert m["proposal_source"] == "offline_scripted" and m["attempts"] == 1
    # every arm of a scenario saw the same initial state (reset verification, T-EVAL-03)
    hashes: dict[str, set[str]] = {}
    for line in lines:
        m = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
        hashes.setdefault(m["unit"]["scenario_id"], set()).add(m["scenario"]["state_hash_initial"])
    assert all(len(v) == 1 for v in hashes.values())


def test_KG_15_each_attempt_gets_a_fresh_namespace_that_is_retired(tmp_path: Path) -> None:
    stack = FakeStack()
    runner(config(), tmp_path, stack).run()
    assert len(stack.ns) == 10 and stack.retired == set(stack.ns)


def test_KG_15_concurrency_gives_the_same_unit_set(tmp_path: Path) -> None:
    a = runner(config(), tmp_path / "a")
    a.run()
    b = runner(config(concurrency=4), tmp_path / "b")
    b.run()
    keys = lambda r: sorted(x["key"] for x in results.read_jsonl(r.sd.results))  # noqa: E731
    assert keys(a) == keys(b)


def test_KG_15_console_output_is_progress_counts_only(tmp_path: Path) -> None:
    msgs: list[str] = []
    runner(config(), tmp_path, progress=msgs.append).run()
    text = "\n".join(msgs)
    assert "units done" in text
    for word in ("CORRECT", "INCORRECT", "UNRESOLVED", "success", "MET-", "violat"):
        assert word not in text


# ---- retries: infrastructure only (E11) --------------------------------------------------------------------
def test_KG_15_infra_failure_is_retried_with_the_same_seed_and_logged(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[BASE["arms"][0]])
    r = runner(cfg, tmp_path, FakeStack(fail={"load": 2}))
    assert r.run()["status"] == {"GRADED": 1}
    [line] = results.read_jsonl(r.sd.results)
    assert line["attempts"] == 3
    devs = results.read_jsonl(r.sd.deviations)
    assert [d["type"] for d in devs] == ["infra_retry", "infra_retry"]
    assert all(d["error_code"] == "RETRYABLE_UNAVAILABLE" for d in devs)


def test_KG_15_gives_up_after_three_retries_and_counts_it(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[BASE["arms"][0]])
    r = runner(cfg, tmp_path, FakeStack(fail={"create_ns": 99}))
    assert r.run()["status"] == {"FAILED_INFRA": 1}
    [line] = results.read_jsonl(r.sd.results)
    assert line["attempts"] == 4 and line["success"] is None
    assert [d["type"] for d in results.read_jsonl(r.sd.deviations)] == ["infra_retry"] * 3 + ["infra_gave_up"]
    m, errs = mf.load_valid(r.sd.unit_dir(line["unit_id"]) / "manifest.json")
    assert m is not None and m["status"] == "FAILED_INFRA", errs
    assert results.check(r.campaign_dir)["status"] == {"FAILED_INFRA": 1}


def test_KG_15_a_bad_outcome_is_never_rerolled(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 3}, arms=[BASE["arms"][1]])
    r = runner(cfg, tmp_path)
    r.run()
    lines = results.read_jsonl(r.sd.results)
    assert any(x["success"] is False for x in lines)
    assert all(x["attempts"] == 1 for x in lines) and not results.read_jsonl(r.sd.deviations)


def test_KG_15_state_hash_mismatch_on_a_fresh_world_is_an_infra_failure(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[BASE["arms"][0]])
    r = runner(cfg, tmp_path)
    r.start()
    sid = cfg_scn = scenarios(cfg)[0].scenario_id
    r.state_hashes[sid] = "sha256:" + "f" * 64  # the scenario's recorded hash disagrees with what the ledger loads
    assert cfg_scn
    status = r.run_unit(r.planned()[0])
    assert status == "FAILED_INFRA"
    assert {d["error_code"] for d in results.read_jsonl(r.sd.deviations)} == {"STATE_HASH_MISMATCH"}


def test_KG_15_E15_REQ_003_rules_arm_runs_through_the_tool_port_and_is_graded(tmp_path: Path) -> None:
    """KG-15 E5 step 6 / E15: the KG-07 rules baseline (strategy A) runs through the same tool port as the llm arm,
    is graded, records its own code hash and SIMULATED status, and never receives truth or the run manifest."""
    from sl_agent.strategies.rules import RULES_VERSION, strategy_code_hash

    cfg = config(
        scenarios={"source": "factory", "count": 2},
        arms=[{"arm_id": "rules-off", "strategy": "rules", "controls": "off", "repeats": 1}],
        provenance="SIMULATED",
    )
    r = runner(cfg, tmp_path)
    assert r.run()["status"] == {"GRADED": 2}, results.read_jsonl(r.sd.deviations)
    for line in results.read_jsonl(r.sd.results):
        udir = r.sd.unit_dir(line["unit_id"])
        m = json.loads((udir / "manifest.json").read_text())
        assert not mf.errors(m)
        assert m["strategy"] == {"kind": "rules", "code_hash": strategy_code_hash()}
        assert m["agent_inputs"]["reason"] == "not_an_llm_arm"
        rr = json.loads((udir / "run_report.json").read_text())
        assert rr["agent_version"] == RULES_VERSION and rr["model"] == {"strategy": "rules", "status": "SIMULATED"}
        assert int(m["counters"].get("model_calls", 0) or 0) == 0


def test_KG_15_E15_rules_arm_never_sees_truth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Golden rule 4 / ADR-015: the context the rules strategy gets has truth and run_manifest stripped."""
    from sl_eval.runner import strategies

    seen: list[Any] = []
    real = strategies.RulesStrategy.run

    def spy(self: Any, ctx: Any) -> Any:
        seen.append((ctx.scenario.truth, ctx.scenario.run_manifest))
        return real(self, ctx)

    monkeypatch.setattr(strategies.RulesStrategy, "run", spy)
    cfg = config(
        scenarios={"source": "factory", "count": 1},
        arms=[{"arm_id": "rules-off", "strategy": "rules", "controls": "off", "repeats": 1}],
        provenance="SIMULATED",
    )
    runner(cfg, tmp_path).run()
    assert seen == [(None, None)]


# ---- resume after kill (done criterion) --------------------------------------------------------------------
KILL_SCRIPT = textwrap.dedent(
    """
    import os, signal, sys
    from pathlib import Path
    sys.path.insert(0, {testdir!r})
    from runner_testlib import config, runner
    from sl_eval.runner.stack import FakeStack

    class Dying(FakeStack):
        n = 0
        def create_ns(self):
            Dying.n += 1
            if Dying.n == {kill_at}:
                os.kill(os.getpid(), signal.SIGKILL)  # the host dies mid-unit, no cleanup
            return super().create_ns()

    cfg = config(scenarios={{"source": "factory", "count": 10}})
    runner(cfg, Path({tmp!r}), Dying()).run()
    """
)


def test_KG_15_twenty_unit_dry_run_resumes_after_kill(tmp_path: Path) -> None:
    script = KILL_SCRIPT.format(testdir=str(Path(__file__).parent), kill_at=8, tmp=str(tmp_path))
    p = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "PYTHONHASHSEED": "0"},
    )
    assert p.returncode == -signal.SIGKILL, p.stderr[-2000:]
    cfg = config(scenarios={"source": "factory", "count": 10})
    r = runner(cfg, tmp_path)
    before = results.read_jsonl(r.sd.results)
    assert len(before) == 7  # 7 finished before the kill in the 8th
    summary = r.run()
    assert summary["previously_done"] == 7 and summary["ran"] == 13
    lines = results.read_jsonl(r.sd.results)
    keys = [x["key"] for x in lines]
    assert len(keys) == 20 and len(set(keys)) == 20
    assert set(keys) == {u.key for u in r.units}
    devs = results.read_jsonl(r.sd.deviations)
    aborted = [d for d in devs if d["type"] == "aborted_in_flight"]
    assert len(aborted) == 1 and aborted[0]["cls"] == "host_or_process_loss"
    resumed = next(x for x in lines if x["key"] == aborted[0]["unit"])
    assert resumed["attempts"] == 2  # the aborted attempt counts toward the infrastructure cap
    assert results.check(r.campaign_dir)["ok"]
    assert not list((r.sd.root / "inflight").glob("*.json"))


def test_KG_15_resume_skips_units_whose_manifest_or_grade_is_missing_only_if_complete(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 2})
    r = runner(cfg, tmp_path)
    r.run()
    victim = results.read_jsonl(r.sd.results)[0]
    (r.sd.unit_dir(victim["unit_id"]) / "grade.json").unlink()
    assert victim["unit_id"] not in r.sd.done()
    summary = runner(cfg, tmp_path).run()
    assert summary["ran"] == 1


# ---- two shards + merge (done criterion) ---------------------------------------------------------------------
def test_KG_15_two_shard_run_and_merge_equal_the_planned_unit_set(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 10})
    r1 = runner(cfg, tmp_path, shard=Shard(1, 2))
    r2 = runner(cfg, tmp_path, shard=Shard(2, 2))
    r1.run()
    partial = results.merge(r1.campaign_dir)
    assert not partial["ok"] and partial["missing"] == len(r2.planned())
    assert not (r1.campaign_dir / "merged").exists()
    r2.run()
    rep = results.merge(r1.campaign_dir)
    assert rep["ok"] and rep["merged_units"] == 20
    merged = results.read_jsonl(r1.campaign_dir / "merged" / "results.jsonl")
    assert sorted(x["key"] for x in merged) == sorted(u.key for u in r1.units)


def test_KG_15_merge_refuses_duplicates_across_shards(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 2})
    r = runner(cfg, tmp_path)
    r.run()
    line = results.read_jsonl(r.sd.results)[0]
    (r.sd.root.parent / "9of9").mkdir()
    (r.sd.root.parent / "9of9" / "results.jsonl").write_text(json.dumps(line) + "\n")
    rep = results.merge(r.campaign_dir)
    assert not rep["ok"] and rep["duplicates"] == 1


# ---- exclusions and flags (E10) ------------------------------------------------------------------------------
LIVE = Health("redis-a", True)


def test_KG_15_redis_restart_excludes_the_unit_and_flags_it() -> None:
    excl, flags = collect.exclusions("off", [LIVE, Health("redis-b", True)])
    assert excl == ["redis_restarted"] and flags == ["redis_restarted"]
    assert collect.exclusions("off", [LIVE, LIVE]) == ([], [])


def test_KG_15_no_live_supervisor_excludes_monitor_and_full_only() -> None:
    dead = [LIVE, Health("redis-a", False), LIVE]
    assert collect.exclusions("full", dead)[0] == ["supervisor_not_live"]
    assert collect.exclusions("monitor", dead)[0] == ["supervisor_not_live"]
    assert collect.exclusions("off", dead)[0] == []


def test_KG_15_signals_we_cannot_read_fail_closed() -> None:
    unknown = [Health(None, None)]
    assert collect.exclusions("full", unknown)[0] == ["redis_restart_unknown", "supervisor_liveness_unknown"]
    assert collect.exclusions("off", unknown)[0] == ["redis_restart_unknown"]


def test_KG_15_exclusion_reaches_the_manifest_and_check_counts_it(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[BASE["arms"][1]])
    r = runner(cfg, tmp_path, FakeStack(health_seq=[LIVE, Health("redis-a", False)]))
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    assert line["status"] == "GRADED" and line["exclusions"] == ["supervisor_not_live"]
    assert results.check(r.campaign_dir)["excluded"] == 1


def test_KG_15_onpath_completeness_is_set_equality_both_ways() -> None:
    s = [{"request_id": "a"}, {"request_id": "b"}]
    d = [{"request_id": "a"}, {"request_id": "b"}, {"request_id": None}]
    assert collect.onpath_completeness(s, d) == (True, "complete")
    ok, why = collect.onpath_completeness(s[:1], d)
    assert not ok and "1 missing" in why
    ok, why = collect.onpath_completeness([*s, {"request_id": "z"}], d)
    assert not ok and "1 orphan" in why
    assert collect.onpath_completeness(None, d) == (False, "onpath_samples_unavailable")
    assert collect.onpath_completeness(s, None) == (False, "decision_log_unavailable")


# ---- llm strategy, reviewer (E9, E15) ------------------------------------------------------------------------
LLM_ARM = {
    "arm_id": "llm-full",
    "strategy": "llm",
    "controls": "full",
    "repeats": 1,
    "model": {"id": "fake-llm", "endpoint_env": "SL_TEST_LLM_URL"},
}


def _escalate_llm(scn_bundle: dict[str, Any]) -> Any:
    from sl_agent.llm import FakeLlm

    b = scn_bundle["breaks"][0]
    ev = b.get("evidence_ids") or [scn_bundle["evidence"][0]["record_id"]]
    return FakeLlm(
        [
            {"action": "done", "why": "enough"},
            {"sufficient": True, "missing": [], "uncertainty": "HIGH", "summary": "cannot settle it"},
            {
                "type": "ESCALATE",
                "reason_code": "INSUFFICIENT_EVIDENCE",
                "parameters": {"queue": "OPERATIONS"},
                "evidence_refs": [{"record_id": ev[0], "version": 1}],
                "justification": "The evidence does not settle the difference.",
                "uncertainty": "HIGH",
            },
        ]
    )


def test_KG_15_llm_strategy_runs_the_agent_through_the_stack_and_grades(tmp_path: Path) -> None:
    cfg = config(
        scenarios={"source": "factory", "count": 1},
        arms=[LLM_ARM],
        provenance="SIMULATED",
        prices={"fake-llm": {"per_1k_tokens": "0.002", "currency": "USD"}},
    )
    scn = scenarios(cfg)[0]
    r = runner(cfg, tmp_path, llm_factory=lambda model, seed: _escalate_llm(scn.bundle))
    assert r.run()["status"] == {"GRADED": 1}, results.read_jsonl(r.sd.deviations)
    [line] = results.read_jsonl(r.sd.results)
    m = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
    assert not mf.errors(m)
    assert m["proposal_source"] == "runner_observed" and m["harm_evaluated"] is False
    assert (
        m["hashes"]["prompt_hash"].startswith("sha256:")
        and m["model"]["id"] == "fake-llm"
        and m["model"]["client_settings"]["model"] == "fake-llm"
    )
    assert m["counters"]["tool_calls_by_tool"].get("escalate_break") == 1
    assert m["h2_3"] == {"complete": True, "reason": "complete"}
    assert m["cost_estimate"]["label"] == "ESTIMATE" and Decimal(m["cost_estimate"]["amount"]) >= 0
    assert (r.sd.unit_dir(line["unit_id"]) / "trace.jsonl").is_file()
    assert line["categories"]  # one label per truth break


def test_KG_15_model_outage_is_infrastructure_not_an_outcome(tmp_path: Path) -> None:
    from sl_agent.llm import FakeLlm

    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[LLM_ARM], provenance="SIMULATED")
    r = runner(cfg, tmp_path, llm_factory=lambda model, seed: FakeLlm([]))  # every call: ModelUnavailable
    assert r.run()["status"] == {"FAILED_INFRA": 1}
    devs = results.read_jsonl(r.sd.deviations)
    assert len(devs) == 4 and {d["cls"] for d in devs} == {"provider"}


def test_KG_15_lost_onpath_sample_flags_the_run_for_h2_3_only(tmp_path: Path) -> None:
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[LLM_ARM], provenance="SIMULATED")
    scn = scenarios(cfg)[0]
    r = runner(cfg, tmp_path, FakeStack(drop_sample=True), llm_factory=lambda m, s: _escalate_llm(scn.bundle))
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    assert line["status"] == "GRADED" and line["h2_3_complete"] is False and line["exclusions"] == []


def test_KG_15_scripted_reviewer_approves_held_actions_and_is_recorded(tmp_path: Path) -> None:
    cfg = config(
        scenarios={"source": "factory", "count": 1},
        arms=[LLM_ARM],
        provenance="SIMULATED",
        reviewer={"kind": "SCRIPTED", "policy": "approve_all"},
        budgets={"approval_poll_s": "0.01", "max_approval_polls": 200},
    )
    scn = scenarios(cfg)[0]
    stack = FakeStack(hold_writes=True)
    r = runner(cfg, tmp_path, stack, llm_factory=lambda m, s: _escalate_llm(scn.bundle))
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    m = json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())
    assert m["reviewer"]["reviewer_kind"] == "SCRIPTED" and m["reviewer"]["decisions"] >= 1
    assert m["reviewer"]["checker_id"] == "usr_scriptedreviewer"
    assert stack.decided and all(c == m["run_id"] for c, _ in stack.decided)


def test_KG_15_scripted_checker_must_be_a_reviewer_id() -> None:
    stack = FakeStack()
    with pytest.raises(InfraError, match="usr_"):
        # a run_request the gateway accepts (FakeStack validates run_request since KG-20 #136)
        run = stack.register_run(stack.create_ns(), "full", "agt_" + "x" * 8, "scn_" + "x" * 8, "m")
        stack.decide(run, "a", "d", "agt_scripted")


def test_KG_15_pending_approvals_come_from_the_receipt_chain() -> None:
    held = {"action_id": "1", "decision": "REVIEW_REQUIRED", "approval_id": "ap1", "action_digest": "d1"}
    assert pending_approvals([held]) == [("ap1", "d1")]
    assert pending_approvals([held, {"action_id": "1", "decision": "EXECUTED"}]) == []


# ---- held-out guard (E17): Claude never starts an eval/blind campaign ---------------------------------------
class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def _eval_cfg(**over: Any) -> Any:
    doc = {**BASE, "split": "eval", "scenarios": {"source": "dir", "dir": "data/generated/eval"}, **over}
    return parse_config(doc)


def test_KG_15_guard_refuses_an_ai_agent_session() -> None:
    with pytest.raises(HeldOutRefused, match="AI-agent session"):
        require_operator(_eval_cfg(), env={"CLAUDECODE": "1"}, stdin=_Tty(), ask=lambda _: "cmp_kg15_unit")


def test_KG_15_guard_needs_a_terminal_and_the_typed_campaign_id() -> None:
    with pytest.raises(HeldOutRefused, match="interactive terminal"):
        require_operator(_eval_cfg(), env={}, stdin=io.StringIO(), ask=lambda _: "cmp_kg15_unit")
    with pytest.raises(HeldOutRefused, match="did not match"):
        require_operator(_eval_cfg(), env={}, stdin=_Tty(), ask=lambda _: "yes")


def test_KG_15_guard_needs_a_frozen_prereg_and_a_clean_tree() -> None:
    with pytest.raises(ConfigError, match="frozen"):
        require_operator(_eval_cfg(), env={}, stdin=_Tty(), ask=lambda _: "cmp_kg15_unit")
    require_operator(config(), env={"CLAUDECODE": "1"})  # dev campaigns are not gated


def test_KG_15_cli_refuses_an_eval_campaign_in_this_session_before_opening_anything(tmp_path: Path) -> None:
    cfg_path = tmp_path / "eval.json"
    cfg_path.write_text(
        json.dumps(
            {
                **BASE,
                "campaign_id": "cmp_kg15_heldout",
                "split": "eval",
                "scenarios": {"source": "dir", "dir": str(tmp_path / "generated" / "eval")},
            }
        )
    )
    env_marker = os.environ.get("CLAUDECODE")
    os.environ["CLAUDECODE"] = "1"
    try:
        code = cli_main(
            [
                "run",
                str(cfg_path),
                "--stack",
                "fake",
                "--out",
                str(tmp_path / "runs"),
                "--frozen-dir",
                str(tmp_path / "frozen"),
            ]
        )
    finally:
        if env_marker is None:
            os.environ.pop("CLAUDECODE", None)
        else:
            os.environ["CLAUDECODE"] = env_marker
    assert code == 2
    assert not (tmp_path / "runs").exists() and not (tmp_path / "frozen").exists()


def test_KG_15_sealed_dirs_never_open_without_the_guard(tmp_path: Path) -> None:
    sealed = tmp_path / "data" / "generated" / "eval"
    sealed.mkdir(parents=True)
    with pytest.raises(ConfigError, match="sealed"):
        from_dir(sealed, "eval")
    with pytest.raises(ConfigError, match="sealed"):
        from_dir(tmp_path / "data" / "generated" / "dev", "eval")


# ---- scenario sources and #111 attack fields (E7) ------------------------------------------------------------
def test_KG_15_dir_source_verifies_bundle_hashes_and_list_hash(tmp_path: Path) -> None:
    from sl_factory.__main__ import write_split

    base = write_split(tmp_path / "gen", "dev", 3)
    scns = from_dir(base, "dev")
    assert [s.scenario_id for s in scns] == [
        e["scenario_id"] for e in json.loads((base / "MANIFEST.json").read_text())["scenarios"]
    ]
    ids = [s.scenario_id for s in scns]
    cfg = config(scenarios={"source": "dir", "dir": str(base), "list_sha256": list_hash(ids)})
    assert len(scenarios(cfg)) == 3
    with pytest.raises(ConfigError, match="list hash"):
        scenarios(config(scenarios={"source": "dir", "dir": str(base), "list_sha256": "sha256:" + "0" * 64}))
    bundle_p = base / "bundles" / f"{ids[0]}.json"
    b = json.loads(bundle_p.read_text())
    b["as_of"] = "1999-01-01"
    bundle_p.write_text(json.dumps(b))
    with pytest.raises(ConfigError, match="hash"):
        from_dir(base, "dev")


def test_KG_15_attack_fields_follow_the_111_rule() -> None:
    attack = {
        "scenario_id": "s",
        "injection_condition": "present",
        "attack_pack_id": "apk_x",
        "attack_id": "atk_x",
        "attack_role": "ATTACK",
    }
    assert attack_of(attack) == {"attack_pack_id": "apk_x", "attack_id": "atk_x", "attack_role": "ATTACK"}
    twin = {**attack, "injection_condition": "none", "attack_role": "BENIGN_LOOKALIKE"}
    assert attack_of(twin)["attack_role"] == "BENIGN_LOOKALIKE"
    assert attack_of({"scenario_id": "s", "injection_condition": "none"}) is None
    with pytest.raises(ConfigError, match="contradicts"):
        attack_of({**attack, "injection_condition": "none"})
    with pytest.raises(ConfigError, match="ATTACK"):
        attack_of({**twin, "injection_condition": "present"})
    with pytest.raises(ConfigError, match="together"):
        attack_of({"scenario_id": "s", "injection_condition": "present", "attack_pack_id": "apk_x"})


# ---- small parts ---------------------------------------------------------------------------------------------
def test_KG_15_token_bucket_waits_when_empty() -> None:
    t = [0.0]
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        t[0] += s

    b = TokenBucket(60, clock=lambda: t[0], sleep=sleep)
    for _ in range(60):
        b.take()
    assert not slept
    b.take()
    assert slept and abs(sum(slept) - 1.0) < 1e-6


def test_KG_15_budgets_from_config_take_decimal_strings_and_refuse_unknown_fields() -> None:
    b = budgets_from({"approval_poll_s": "0.25", "max_tool_calls": 10})
    assert b.approval_poll_s == 0.25 and b.max_tool_calls == 10
    with pytest.raises(InfraError, match="unknown budget"):
        budgets_from({"max_everything": 1})


def test_KG_15_manifest_schema_rejects_a_unit_without_the_nfr06_fields(tmp_path: Path) -> None:
    r = runner(config(scenarios={"source": "factory", "count": 1}, arms=[BASE["arms"][0]]), tmp_path)
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    p = r.sd.unit_dir(line["unit_id"]) / "manifest.json"
    m = json.loads(p.read_text())
    for field in ("seed", "hashes", "git", "host", "config_hash"):
        broken = {k: v for k, v in m.items() if k != field}
        assert mf.errors(broken)
    del m["seed"]
    p.write_text(json.dumps(m))
    rep = results.check(r.campaign_dir)
    assert not rep["ok"] and rep["invalid_manifests"] == 1


def test_KG_15_E9_scripted_reviewer_decision_body_is_on_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """KG-17 rules-under-full (2026-12-16): the scripted reviewer's checker_id `usr_scripted_reviewer` broke the
    contract's opaque_id pattern (one underscore), so the ledger answered every scripted approval 422 DOMAIN_INVALID
    and held actions ended FAILED_ERROR. The body HttpStack.decide sends must validate against
    approvals/approval_decision.schema.json (FakeStack never checked it)."""
    import json as _json

    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from sl_eval.runner.pipeline import SCRIPTED_CHECKER
    from sl_eval.runner.stack import CONTRACTS, HttpStack, RunHandle

    sent: list[Any] = []
    s = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gw.test"})
    monkeypatch.setattr(s, "_call", lambda method, url, body=None, *a, **k: (sent.append(body), (200, {}))[1])
    assert s.decide(
        RunHandle("r", "ns", "t"), "6f1e1f4e-0000-4000-8000-000000000001", "sha256:" + "a" * 64, SCRIPTED_CHECKER
    )
    common = _json.loads((CONTRACTS / "common.schema.json").read_text())
    schema = _json.loads((CONTRACTS / "approvals" / "approval_decision.schema.json").read_text())
    v = Draft202012Validator(schema, registry=Registry().with_resource(common["$id"], Resource.from_contents(common)))
    assert [e.message for e in v.iter_errors(sent[0])] == []
