"""SH-07 run-one front door (plan docs/plans/SH-07.md V1–V8). FakeStack in CI; the live slice skips without a stack."""

from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sl_eval.runner import one
from sl_eval.runner.config import parse_config
from sl_eval.runner.stack import FakeStack, HttpStack, InfraError, RunHandle

TRUTH_WORDS = ("root_cause", "expected_state_delta", "allowed_outcomes", "forbidden_outcomes")


def _gen(types_by_index: dict[int, list[str]]) -> Any:
    def gen(i: int) -> Any:
        types = types_by_index.get(i, ["B2_QUANTITY_X", "B3_PRICE_Y"])
        return SimpleNamespace(scenario_id=f"scn_idx{i:04d}", truth={"breaks": [{"break_type": t} for t in types]})

    return gen


def test_SH_07_pick_family_is_first_single_break_dev_index() -> None:
    gen = _gen({0: ["B1_A", "B2_B"], 3: ["B1_TIMING_CUTOFF"], 5: ["B1_TIMING_CUTOFF"]})
    assert one.pick("B1", search=10, gen=gen) == (3, "scn_idx0003")  # 0 has two breaks: not a single-break case


def test_SH_07_pick_index_and_scenario_id() -> None:
    gen = _gen({})
    assert one.pick("7", gen=gen) == (7, "scn_idx0007")
    assert one.pick("scn_idx0004", search=10, gen=gen) == (4, "scn_idx0004")


def test_SH_07_pick_fails_closed_with_the_kg04_hint_for_missing_families() -> None:
    with pytest.raises(one.PickError, match=r"B7 .*KG-04"):
        one.pick("B7", search=5, gen=_gen({}))
    with pytest.raises(one.PickError, match="not a dev scenario"):
        one.pick("scn_nope", search=5, gen=_gen({}))
    for bad in ("B9", "eval/0", "../x", ""):
        with pytest.raises(one.PickError):
            one.pick(bad, search=5, gen=_gen({}))


def test_SH_07_pick_B1_on_the_real_dev_factory_is_deterministic() -> None:
    a = one.pick("B1", search=50)
    assert a == one.pick("B1", search=50)
    assert a[1].startswith("scn_")


@pytest.mark.parametrize("strategy", ["llm", "scripted"])
def test_SH_07_config_is_a_valid_dev_exploratory_campaign(strategy: str) -> None:
    doc = one.build_config(
        3, "scn_abc", controls="off", strategy=strategy, model="qwen3:8b", policy="oracle", stamp="20261211T000000"
    )
    cfg = parse_config(doc)
    assert cfg.split == "dev" and doc["exploratory"] is True
    assert doc["scenarios"] == {"source": "factory", "indexes": [3]}
    assert doc["provenance"] == ("REAL_LLM_RUN" if strategy == "llm" else "SCRIPTED")
    if strategy == "llm":
        assert doc["arms"][0]["model"]["endpoint_env"] == "SL_LLM_URL"  # a variable name, never a URL or key


def test_SH_07_new_campaign_id_per_invocation() -> None:
    kw: dict[str, Any] = {"controls": "off", "strategy": "llm", "model": "m", "policy": "oracle"}
    a = one.build_config(1, "scn_x", stamp="20261211T000000", **kw)["campaign_id"]
    b = one.build_config(1, "scn_x", stamp="20261211T000001", **kw)["campaign_id"]
    assert a != b


def test_SH_07_scripted_b1_end_to_end_on_fake_stack_is_graded_and_stored(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = one.main(["--scn", "B1", "--strategy", "scripted", "--stack", "fake", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0, out
    rep = json.loads(out[out.index("{") :])
    assert rep["status"] == "GRADED" and rep["provenance"] == "SCRIPTED"
    assert all(b["category"] == "CORRECT_CLOSURE" for b in rep["breaks"].values())
    unit = Path(rep["unit_dir"])
    for f in ("manifest.json", "record.json", "grade.json"):
        assert (unit / f).is_file()
    assert not any(w in out for w in TRUTH_WORDS), "run-one must never print truth"


def test_SH_07_llm_on_fake_stack_is_labelled_simulated(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from sl_agent.llm import FakeLlm

    def factory(model: dict[str, Any], seed: int) -> Any:
        return FakeLlm([])

    rc = one.main(["--scn", "B1", "--strategy", "llm", "--stack", "fake", "--out", str(tmp_path)], llm_factory=factory)
    out = capsys.readouterr().out
    rep = json.loads(out[out.index("{") :])
    assert rep["provenance"] == "SIMULATED"
    assert rc in (0, 1)  # a scriptless fake model may not resolve the break; the label is what this test pins


def test_SH_07_refuses_bad_scn_with_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert one.main(["--scn", "eval", "--stack", "fake", "--out", str(tmp_path)]) == 2
    assert "refused" in capsys.readouterr().err


# ---- HttpStack: not-deployed routes (V4) and per-service operator tokens -------------------------------------
ENV = {
    "SL_LEDGER_ADMIN_URL": "http://ledger.test:8081",
    "SL_GATEWAY_URL": "http://gateway.test:8080",
    "SL_MCP_URL": "http://mcp.test:8000/mcp",
    "SL_LEDGER_OPERATOR_TOKEN": "L" * 40,
    "SL_GATEWAY_OPERATOR_TOKEN": "G" * 40,
}
RUN = RunHandle("00000000-0000-4000-8000-000000000001", "ns-1", "tok")


def _http(monkeypatch: pytest.MonkeyPatch, answers: list[tuple[int, Any]], seen: list[urllib.request.Request]) -> None:
    def fake_urlopen(req: urllib.request.Request, timeout: float = 0) -> Any:
        seen.append(req)
        status, body = answers.pop(0)
        raw = b"" if body is None else json.dumps(body).encode()
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "x", {}, io.BytesIO(raw))  # type: ignore[arg-type]

        class R(io.BytesIO):
            def __enter__(self) -> R:
                return self

            def __exit__(self, *a: object) -> None:
                return None

        r = R(raw)
        r.status = status  # type: ignore[attr-defined]
        return r

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)


def test_SH_07_route_not_deployed_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []
    spring_404 = {"timestamp": "2026-12-11T00:00:00Z", "status": 404, "error": "Not Found", "path": "/x"}
    _http(monkeypatch, [(404, spring_404), (404, spring_404), (404, spring_404)], seen)
    s = HttpStack(ENV)
    assert s.receipts(RUN) is None
    assert s.onpath_samples(RUN) is None
    assert s.end_check(RUN) is None


def test_SH_07_contracted_404_still_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []
    contracted = {"error_code": "PERMISSION_DENIED", "message": "unknown run", "request_id": "r"}
    _http(monkeypatch, [(404, contracted), (404, contracted)], seen)
    s = HttpStack(ENV)
    with pytest.raises(InfraError):
        s.receipts(RUN)
    with pytest.raises(InfraError):
        s.end_check(RUN)


def test_SH_07_404_on_a_later_page_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []
    _http(monkeypatch, [(200, {"run_id": RUN.run_id, "items": [], "next_after_seq": 3}), (404, None)], seen)
    with pytest.raises(InfraError):
        HttpStack(ENV).receipts(RUN)


def test_SH_07_each_operator_token_goes_only_to_its_service(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []
    tok = {"run_id": RUN.run_id, "token": "t", "expires_at": "2026-12-11T01:00:00Z"}
    _http(monkeypatch, [(201, {"ns": "ns-1"}), (201, tok)], seen)
    s = HttpStack(ENV)
    s.create_ns()
    s.register_run("ns-1", "off", "agt_x", "scn_x", "manifests/u")
    ledger_req, gw_req = seen
    assert ledger_req.get_header("Authorization") == "Bearer " + "L" * 40
    assert gw_req.get_header("Authorization") == "Bearer " + "G" * 40
    assert "token" not in repr(s).lower() or "L" * 40 not in repr(s)


# ---- live slice (needs `make up PROFILES="core app"` and a local model) -------------------------------------
@pytest.mark.skipif(
    not (os.environ.get("SL_SH07_LIVE") and os.environ.get("SL_LEDGER_OPERATOR_TOKEN")),
    reason="live slice: set SL_SH07_LIVE=1 with the stack up (make run-one does this); PLANNED in CI",
)
def test_SH_07_live_b1_controls_off_is_graded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:  # pragma: no cover
    rc = one.main(["--scn", "B1", "--controls", "off", "--strategy", "llm", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    rep = json.loads(out[out.index("{") :])
    assert rep["status"] == "GRADED", out
    assert rc == 0


# ---- review #160 should-fix (Om): record where graded receipts came from; confirmatory runs fail closed ------------
class _NoReceiptRoute(FakeStack):
    """A stack whose ledger receipts export answers an untyped 404 (route not deployed or URL misrouted)."""

    def receipts(self, run: Any) -> None:  # type: ignore[override]
        return None


def _llm_unit(tmp_path: Path, stack: FakeStack, **over: Any) -> tuple[Any, dict[str, Any] | None]:
    from runner_testlib import config, runner, scenarios
    from test_kg_15_runner import LLM_ARM, _escalate_llm

    arm = over.pop("arm", LLM_ARM)
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[arm], provenance="SIMULATED", **over)
    scn = scenarios(cfg)[0]
    r = runner(cfg, tmp_path, stack=stack, llm_factory=lambda model, seed: _escalate_llm(scn.bundle))
    return r, cfg


def _manifest(r: Any) -> dict[str, Any]:
    from sl_eval.runner import results

    [line] = results.read_jsonl(r.sd.results)
    return json.loads((r.sd.unit_dir(line["unit_id"]) / "manifest.json").read_text())


def test_SH_07_manifest_records_ledger_receipts_source(tmp_path: Path) -> None:
    r, _ = _llm_unit(tmp_path, FakeStack())
    assert r.run()["status"] == {"GRADED": 1}
    m = _manifest(r)
    from sl_eval.runner import manifest as mf

    assert not mf.errors(m) and m["receipts_source"] == "ledger"


def test_SH_07_manifest_requires_receipts_source(tmp_path: Path) -> None:
    """Post-hoc review of 57b7468: receipts_source is a required manifest field."""
    r, _ = _llm_unit(tmp_path, FakeStack())
    assert r.run()["status"] == {"GRADED": 1}
    m = _manifest(r)
    from sl_eval.runner import manifest as mf

    assert not mf.errors(m)
    del m["receipts_source"]
    assert any("receipts_source" in e for e in mf.errors(m))


def test_SH_07_exploratory_run_labels_observed_receipts_fallback(tmp_path: Path) -> None:
    r, _ = _llm_unit(tmp_path, _NoReceiptRoute())
    assert r.run()["status"] == {"GRADED": 1}
    m = _manifest(r)
    from sl_eval.runner import manifest as mf

    assert not mf.errors(m) and m["receipts_source"] == "observed"


def test_SH_07_confirmatory_run_refuses_to_grade_on_observed_receipts(tmp_path: Path) -> None:
    from sl_agent import prompts
    from sl_eval.runner.pipeline import CampaignAbort
    from test_kg_15_runner import LLM_ARM

    off = {**LLM_ARM, "arm_id": "llm-off", "controls": "off"}  # confirmatory monitor/full is refused (review #193)
    r, _ = _llm_unit(tmp_path, _NoReceiptRoute(), exploratory=False, prompt_hash=prompts.bundle_hash(), arm=off)
    with pytest.raises(CampaignAbort, match="RECEIPTS_ROUTE_MISSING"):
        r.run()
