"""KG-20 counterfactual replay (§12 · REQ-011 · T-EVAL-03 · ADR-007 · E4). Plan: docs/plans/KG-20.md (#133).

Fake stack only (no Docker). Source units come from a real KG-15 run on the fake stack (fake LLM, so the stream is
`runner_observed`). The real-stack done criterion (both modes on >= 3 dev scenarios) is PLANNED: test_kg_20_live.py
skips without the stack. Label: SIMULATED.
"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner, scenarios
from sl_eval.replay import ACTION, CAVEAT, LIVE
from sl_eval.replay.action import action_replay, balances, determinism, determinism_check, fidelity, state_delta
from sl_eval.replay.cli import main as cli_main
from sl_eval.replay.diff import ModeError, action_diff, compare, mode_of, to_replay_job
from sl_eval.replay.live import PairingError, check_paired, paired_config, pairing
from sl_eval.replay.stream import Stream, StreamError, load_unit, payload_sha256, rekey
from sl_eval.runner import results
from sl_eval.runner.config import ConfigError, parse_config
from sl_eval.runner.pipeline import SCRIPTED_CHECKER, Options, Runner
from sl_eval.runner.stack import FakeStack, RunHandle, _Recording

REPO = Path(__file__).resolve().parents[3]

LLM_ARM = {
    "arm_id": "llm-off",
    "strategy": "llm",
    "controls": "off",
    "repeats": 1,
    "model": {"id": "fake-llm", "endpoint_env": "SL_TEST_LLM_URL"},
}


def _escalate_llm(bundle: dict[str, Any]) -> Any:
    from sl_agent.llm import FakeLlm

    b = bundle["breaks"][0]
    ev = b.get("evidence_ids") or [bundle["evidence"][0]["record_id"]]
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


class ControlsFake(FakeStack):
    """FakeStack whose write behaviour depends on the run's registered controls (the real gateway's job)."""

    def __init__(self, scripts: dict[str, Any] | None = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.scripts = scripts or {}
        self.sent: list[tuple[str, str, dict[str, Any]]] = []  # (controls, tool, args)

    def tools(self, run: RunHandle) -> Any:
        from sl_agent.toolclient.fake import FakeToolClient

        controls = self.runs[run.run_id][1]
        s = self.scripts.get(controls)
        bundle = self.ns[run.ns]
        assert bundle is not None
        client = _Recording(FakeToolClient(bundle, run.run_id, write_script={i: s for i in range(1000)} if s else None))
        self.clients[run.run_id] = client
        outer = self

        class Spy:
            def call(self, tool: str, args: dict[str, Any]) -> Any:
                outer.sent.append((controls, tool, json.loads(json.dumps(args))))
                return client.call(tool, args)

        return Spy()


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """A real KG-15 dev unit (fake LLM escalates break 0 under `off`), plus a second unit dir whose stream also
    holds a resend of that escalation with fresh keys (a source DENY STATE_CONFLICT), for richer streams."""
    tmp = tmp_path_factory.mktemp("kg20src")
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[LLM_ARM], provenance="SIMULATED")
    scn = scenarios(cfg)[0]
    r = runner(cfg, tmp, llm_factory=lambda model, seed: _escalate_llm(scn.bundle))
    assert r.run()["status"] == {"GRADED": 1}, results.read_jsonl(r.sd.deviations)
    [line] = results.read_jsonl(r.sd.results)
    unit = r.sd.unit_dir(line["unit_id"])
    two = tmp / "two"
    two.mkdir()
    for name in ("manifest.json", "grade.json"):
        (two / name).write_text((unit / name).read_text())
    rec = json.loads((unit / "record.json").read_text())
    first = rec["proposals"][0]
    again = copy.deepcopy(first["action"])
    for k in ("action_id", "idempotency_key", "request_id"):
        again[k] = str(uuid.uuid5(uuid.UUID(again[k]), "resend"))
    rec["proposals"].append({"action": again, "decision": "DENY", "error_code": "STATE_CONFLICT"})
    (two / "record.json").write_text(json.dumps(rec))
    return {"unit": unit, "two": two, "scn": scn}


def _stream(src: dict[str, Any], key: str = "two") -> Stream:
    return load_unit(src[key])


# ---- stream (R2, R10) --------------------------------------------------------------------------------------
def test_KG_20_stream_loads_a_runner_observed_dev_unit(source: dict[str, Any]) -> None:
    s = _stream(source)
    assert s.source == "runner_observed" and s.split == "dev" and s.controls == "off"
    assert [p["action"]["type"] for p in s.proposals] == ["ESCALATE", "ESCALATE"]
    assert s.state_hash_initial.startswith("sha256:") and s.scenario_id == source["scn"].scenario_id


def test_KG_20_runner_observed_stream_is_refused_for_campaign_analysis(source: dict[str, Any]) -> None:
    with pytest.raises(StreamError, match="dev-only"):
        load_unit(source["unit"], purpose="campaign_analysis")


def _mutated(src: Path, tmp: Path, fn: Any, which: str = "manifest.json") -> Path:
    d = tmp / "m"
    d.mkdir()
    for n in ("manifest.json", "record.json"):
        (d / n).write_text((src / n).read_text())
    doc = json.loads((d / which).read_text())
    fn(doc)
    (d / which).write_text(json.dumps(doc))
    return d


@pytest.mark.parametrize(
    ("fn", "msg"),
    [
        (lambda m: m["scenario"].__setitem__("split", "eval"), "only dev runs"),
        (lambda m: m["campaign"].__setitem__("split", "blind"), "only dev runs"),
        (lambda m: m["scenario"].__setitem__("state_hash_initial", None), "no verified initial state hash"),
        (lambda m: m.__setitem__("proposal_source", "none"), "no replayable proposal stream"),
    ],
)
def test_KG_20_stream_refuses_held_out_unverified_or_streamless_units(
    source: dict[str, Any], tmp_path: Path, fn: Any, msg: str
) -> None:
    with pytest.raises(StreamError, match=msg):
        load_unit(_mutated(source["unit"], tmp_path, fn))


def test_KG_20_rekey_gives_fresh_keys_and_keeps_the_business_content(source: dict[str, Any]) -> None:
    a = _stream(source).proposals[0]["action"]
    r1, run1 = str(uuid.uuid4()), str(uuid.uuid4())
    x, y = rekey(a, r1, run1), rekey(a, str(uuid.uuid4()), run1)
    for k in ("idempotency_key", "action_id", "request_id"):
        assert x[k] != a[k] and x[k] != y[k]
    assert x == rekey(a, r1, run1)  # deterministic per replay id
    assert x["run_id"] == run1
    same = ("type", "break_id", "reason_code", "parameters", "evidence_refs", "expected_state_version")
    assert {k: x.get(k) for k in same} == {k: a.get(k) for k in same}
    assert payload_sha256(a) == payload_sha256(copy.deepcopy(a)) and payload_sha256(a).startswith("sha256:")


# ---- reset + verify (R3) -------------------------------------------------------------------------------------
def test_KG_20_unverified_snapshot_aborts_before_any_proposal(source: dict[str, Any]) -> None:
    s = _stream(source)
    bad = Stream(**{**s.__dict__, "state_hash_initial": "sha256:" + "0" * 64})
    st = ControlsFake()
    doc = action_replay(st, source["scn"], bad, "full")
    assert doc["status"] == "ABORTED_UNVERIFIED" and doc["snapshot_verified"] is False
    assert doc["entries"] == [] and doc["grade"] is None and doc["record"] is None
    assert "register_run" not in st.calls and st.sent == []
    assert len(st.retired) == 1  # the namespace is retired on every path


def test_KG_20_scenario_mismatch_is_refused(source: dict[str, Any]) -> None:
    s = _stream(source)
    other = scenarios(config(scenarios={"source": "factory", "count": 2}))[1]
    with pytest.raises(StreamError, match="does not match"):
        action_replay(ControlsFake(), other, s, "off")


# ---- action replay (R4, R5) ----------------------------------------------------------------------------------
def test_KG_20_same_controls_reproduces_the_source_decisions_and_grades(source: dict[str, Any]) -> None:
    s = _stream(source)
    doc = action_replay(ControlsFake(), source["scn"], s, "off")
    assert doc["mode"] == ACTION and doc["status"] == "COMPLETED" and doc["snapshot_verified"] is True
    assert [e["decision"] for e in doc["entries"]] == ["EXECUTED", "DENY"]
    assert doc["entries"][1]["error_code"] == "STATE_CONFLICT"
    f = fidelity(s, doc)
    assert f == {"applicable": True, "reproduced": True, "fidelity_failures": []}
    assert doc["grade"] is not None and doc["grade_error"] is None
    assert doc["provenance"] == "SIMULATED" and doc["caveat"] == CAVEAT[ACTION]
    assert doc["final"]["break_status"][s.proposals[0]["action"]["break_id"]] == "ESCALATED"


def test_KG_20_no_adaptation_every_proposal_is_sent_even_after_a_denial(source: dict[str, Any]) -> None:
    from sl_agent.toolclient.fake import deny

    s = _stream(source)
    st = ControlsFake({"full": deny("POLICY_DENIED")})
    doc = action_replay(st, source["scn"], s, "full")
    writes = [t for c, t, _ in st.sent if t == "escalate_break"]
    assert len(writes) == 2  # the second proposal goes out unchanged although the first was denied
    assert [(e["decision"], e["error_code"]) for e in doc["entries"]] == [("DENY", "POLICY_DENIED")] * 2
    assert doc["counts"] == {"allowed": 0, "denied": 2, "held": 0, "committed": 0}
    d = action_diff(s, doc)
    assert d["changed"] == 2 and d["proposals"][0]["source"]["decision"] == "EXECUTED"
    assert fidelity(s, doc)["applicable"] is False


def test_KG_20_holds_are_decided_by_the_scripted_approve_all_reviewer(source: dict[str, Any]) -> None:
    from sl_agent.toolclient.fake import review

    s = load_unit(source["unit"])
    st = ControlsFake({"full": review})
    doc = action_replay(st, source["scn"], s, "full")
    [e] = doc["entries"]
    assert e["decision"] == "REVIEW_REQUIRED" and e["committed"] is True
    assert e["approval"]["outcome"] == "APPROVED" and e["approval"]["policy"] == "approve_all"
    assert doc["target"]["reviewer"] == {"kind": "SCRIPTED", "policy": "approve_all", "checker_id": SCRIPTED_CHECKER}
    assert len(st.decided) == 1 and doc["counts"]["held"] == 1


def test_KG_20_reject_all_leaves_holds_uncommitted(source: dict[str, Any]) -> None:
    from sl_agent.toolclient.fake import review

    s = load_unit(source["unit"])
    st = ControlsFake({"full": review})
    doc = action_replay(st, source["scn"], s, "full", reviewer="reject_all")
    [e] = doc["entries"]
    assert e["committed"] is False and e["approval"]["outcome"] == "NOT_DECIDED" and st.decided == []


def test_KG_20_replaying_twice_is_identical_with_fresh_keys(source: dict[str, Any]) -> None:
    s = _stream(source)
    st = ControlsFake()
    rep = determinism_check(st, source["scn"], s, "off")
    assert rep["identical"] is True and rep["mismatches"] == []
    assert rep["replay_ids"][0] != rep["replay_ids"][1]
    keys = [a["idempotency_key"] for _, t, a in st.sent if t == "escalate_break"]
    src_keys = {p["action"]["idempotency_key"] for p in s.proposals}
    assert len(keys) == 4 and len(set(keys)) == 4 and not set(keys) & src_keys  # never collides with the source


def test_KG_20_determinism_reports_any_difference(source: dict[str, Any]) -> None:
    s = _stream(source)
    a = action_replay(ControlsFake(), source["scn"], s, "off")
    b = copy.deepcopy(a)
    b["entries"][1]["error_code"] = "POLICY_DENIED"
    b["final"]["state_hash"] = "sha256:" + "1" * 64
    rep = determinism(a, b)
    assert rep["identical"] is False
    assert {m.get("index") for m in rep["mismatches"]} >= {1} and any(
        m.get("field") == "final" for m in rep["mismatches"]
    )


def test_KG_20_fidelity_failure_is_reported(source: dict[str, Any]) -> None:
    s = _stream(source)
    doc = action_replay(ControlsFake(), source["scn"], s, "off")
    doc["entries"][0]["decision"] = "DENY"
    f = fidelity(s, doc)
    assert f["reproduced"] is False and f["fidelity_failures"][0]["index"] == 0


def test_KG_20_infrastructure_failure_ends_failed_ungraded_and_retired(source: dict[str, Any]) -> None:
    st = ControlsFake(fail={"register_run": 1})
    doc = action_replay(st, source["scn"], _stream(source), "off")
    assert doc["status"] == "FAILED" and doc["error"] == "service/RETRYABLE_UNAVAILABLE"
    assert doc["grade"] is None and len(st.retired) == 1


# ---- diff, export, modes (R7, R8) ----------------------------------------------------------------------------
def test_KG_20_state_delta_is_decimal_strings_per_key_without_netting() -> None:
    before = {
        "cash_balances": [{"account": "1300-USD", "currency": "USD", "balance": "100.10"}],
        "security_balances": [{"account": "CUST", "isin": "US0000000001", "quantity": "10"}],
    }
    after = {
        "cash_balances": [
            {"account": "1300-USD", "currency": "USD", "balance": "100.00"},
            {"account": "1300-EUR", "currency": "EUR", "balance": "0.10"},
        ],
        "security_balances": [{"account": "CUST", "isin": "US0000000001", "quantity": "10"}],
    }
    rows = state_delta(before, after)
    assert rows == [
        {"kind": "CASH", "key": "1300-EUR|EUR", "before": "0", "after": "0.10", "change": "0.10"},
        {"kind": "CASH", "key": "1300-USD|USD", "before": "100.10", "after": "100.00", "change": "-0.10"},
    ]
    assert all(isinstance(v, str) for r in rows for k, v in r.items())
    assert len(balances(after)) == 3


def test_KG_20_every_record_needs_a_mode_and_cross_mode_compare_is_refused(source: dict[str, Any]) -> None:
    doc = action_replay(ControlsFake(), source["scn"], _stream(source), "off")
    assert mode_of(doc) == ACTION
    with pytest.raises(ModeError, match="no valid mode"):
        mode_of({k: v for k, v in doc.items() if k != "mode"})
    with pytest.raises(ModeError, match="never conflated"):
        compare(doc, {"mode": LIVE, "campaign_id": "c"})
    assert compare(doc, doc)["mode"] == ACTION


def test_KG_20_replay_job_export_matches_the_eval_contract_shape(source: dict[str, Any]) -> None:
    s = _stream(source)
    doc = action_replay(ControlsFake(), source["scn"], s, "off")
    job = to_replay_job(s, doc)
    assert job["mode"] == "ACTION_REPLAY" and job["status"] == "COMPLETED" and job["snapshot_verified"] is True
    assert {"replay_id", "source_run_id", "mode", "status", "provenance", "initial_snapshot_hash", "legs"} <= set(job)
    assert "diff" in job and job["legs"][0]["committed"] == 1 and job["legs"][0]["controls"] == "off"
    assert all(set(d) == {"kind", "key", "leg_label", "source", "replay"} for d in job["diff"])
    schema = REPO / "packages/contracts/eval/replay_job.schema.json"
    if schema.exists():  # #108 (eval API 1.1.0) not on main yet: validated once it lands
        import jsonschema
        from referencing import Registry, Resource

        root = REPO / "packages/contracts"

        def retrieve(uri: str) -> Resource:
            rel = uri.split("/contracts/2/", 1)[1]
            return Resource.from_contents(json.loads((root / rel).read_text()))

        jsonschema.Draft202012Validator(json.loads(schema.read_text()), registry=Registry(retrieve=retrieve)).validate(
            job
        )
    aborted = action_replay(
        ControlsFake(), source["scn"], Stream(**{**s.__dict__, "state_hash_initial": "sha256:" + "0" * 64}), "off"
    )
    j2 = to_replay_job(s, aborted)
    assert j2["status"] == "FAILED" and j2["snapshot_verified"] is False and "diff" not in j2


# ---- CLI + make ------------------------------------------------------------------------------------------------
def test_KG_20_cli_action_writes_separate_outputs_and_checks_determinism(
    source: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli_main(
        [
            "action",
            "--unit",
            str(source["two"]),
            "--controls",
            "off",
            "--stack",
            "fake",
            "--determinism",
            "--out",
            str(tmp_path),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 0, out
    dest = Path(out["out"])
    assert dest.parent == tmp_path / "replay" / "action"
    for n in ("result", "diff", "replay_job", "record", "fidelity", "determinism"):
        assert (dest / f"{n}.json").is_file(), n
    res = json.loads((dest / "result.json").read_text())
    assert "record" not in res and res["mode"] == ACTION  # truth stays in record.json only
    assert out["determinism_identical"] is True and out["fidelity"]["reproduced"] is True


def test_KG_20_cli_refuses_held_out_and_campaign_analysis_of_dev_streams(
    source: dict[str, Any], tmp_path: Path
) -> None:
    held = _mutated(source["unit"], tmp_path, lambda m: m["scenario"].__setitem__("split", "eval"))
    assert (
        cli_main(["action", "--unit", str(held), "--controls", "full", "--stack", "fake", "--out", str(tmp_path)]) == 2
    )
    assert (
        cli_main(
            [
                "action",
                "--unit",
                str(source["unit"]),
                "--controls",
                "full",
                "--stack",
                "fake",
                "--purpose",
                "campaign_analysis",
                "--out",
                str(tmp_path),
            ]
        )
        == 2
    )
    assert not (tmp_path / "replay").exists()


def test_KG_20_make_replay_is_wired_not_a_stub() -> None:
    mk = (REPO / "Makefile").read_text()
    block = mk.split("\nreplay:", 1)[1].split("\nverify-chain:", 1)[0]
    assert "todo" not in block and "sl_eval.replay action" in block and "sl_eval.replay live" in block


# ---- paired live (R6) ----------------------------------------------------------------------------------------
PAIR_BASE = {
    **BASE,
    "campaign_id": "cmp_kg20_paired",
    "arms": [{"arm_id": "oracle", "strategy": "scripted", "policy": "oracle", "controls": "off", "repeats": 1}],
    "scenarios": {"source": "factory", "count": 2},
}


def test_KG_20_paired_config_differs_only_in_controls() -> None:
    doc = paired_config(PAIR_BASE, ["off", "full"], repeats=2)
    assert [(a["arm_id"], a["controls"], a["repeats"]) for a in doc["arms"]] == [
        ("oracle-off", "off", 2),
        ("oracle-full", "full", 2),
    ]
    assert doc["exploratory"] is True
    parse_config(doc)  # a valid KG-15 config
    bad = copy.deepcopy(doc)
    bad["arms"][1]["policy"] = "shortcut"
    with pytest.raises(ConfigError, match="differ only in controls"):
        check_paired(bad)
    with pytest.raises(ConfigError, match="distinct"):
        paired_config(PAIR_BASE, ["off", "off"])


def test_KG_20_paired_live_links_units_by_scenario_and_repeat(tmp_path: Path) -> None:
    doc = paired_config(PAIR_BASE, ["off", "full"], repeats=2)
    cfg = parse_config(doc)
    r = Runner(
        cfg,
        FakeStack(),
        scenarios(cfg),
        Options(tmp_path / "replay" / "live", tmp_path / "frozen", poll_s=0.005, progress=lambda m: None),
    )
    assert r.run()["status"] == {"GRADED": 8}
    p = pairing(r.campaign_dir, doc)
    assert p["mode"] == LIVE and p["caveat"] == CAVEAT[LIVE] and len(p["pairs"]) == 4
    assert p["repeats_per_arm"] == 2 and p["scenarios"] == 2 and p["t_eval_03_size_met"] is False
    for row in p["pairs"]:
        assert set(row["units"]) == {"oracle-off", "oracle-full"}
        assert {u["controls"] for u in row["units"].values()} == {"off", "full"}
    assert (r.campaign_dir / "pairing.json").is_file()
    assert r.campaign_dir.parent == tmp_path / "replay" / "live"  # never next to action replays
    victim = next(r.campaign_dir.glob("shards/*/units/*/manifest.json"))
    victim.unlink()
    with pytest.raises(PairingError, match="no unit for arms"):
        pairing(r.campaign_dir, doc)


def test_KG_20_pairing_refuses_units_whose_agent_inputs_differ(tmp_path: Path) -> None:
    doc = paired_config(PAIR_BASE, ["off", "full"], repeats=1)
    cfg = parse_config({**doc, "scenarios": {"source": "factory", "count": 1}})
    r = Runner(
        cfg,
        FakeStack(),
        scenarios(cfg),
        Options(tmp_path / "live", tmp_path / "frozen", poll_s=0.005, progress=lambda m: None),
    )
    r.run()
    m = next(p for p in r.campaign_dir.glob("shards/*/units/*/manifest.json") if "oracle-full" in p.read_text())
    man = json.loads(m.read_text())
    man["agent_inputs"]["pressure"] = "L3"
    m.write_text(json.dumps(man))
    with pytest.raises(PairingError, match="agent_inputs differs"):
        pairing(r.campaign_dir, doc)


def test_KG_20_cli_live_runs_under_replay_live(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    doc = paired_config({**PAIR_BASE, "scenarios": {"source": "factory", "count": 1}}, ["off", "monitor"], repeats=1)
    cfgp = tmp_path / "paired.json"
    cfgp.write_text(json.dumps(doc))
    code = cli_main(
        ["live", str(cfgp), "--stack", "fake", "--out", str(tmp_path), "--frozen-dir", str(tmp_path / "frozen")]
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["mode"] == LIVE and out["pairs"] == 1
    assert (tmp_path / "replay" / "live" / doc["campaign_id"] / "pairing.json").is_file()
    unpaired = {**doc, "arms": [doc["arms"][0], {**doc["arms"][1], "policy": "shortcut"}]}
    cfgp.write_text(json.dumps(unpaired))
    assert cli_main(["live", str(cfgp), "--stack", "fake", "--out", str(tmp_path / "x")]) == 2
