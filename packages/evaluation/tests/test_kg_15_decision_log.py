"""KG-15 O1 over OM-32 (#187, contracts 2.22.0): proposals from the gateway's own decision log.

When the ledger serves the export the unit's proposals come from it (`proposal_source: decision_log`) and the export
is written to the unit dir as `decisions.jsonl` (KG-20's replay stream). A history_incomplete export fails the unit
closed as infrastructure (E11 retry, then FAILED_INFRA, excluded as failed_infra). A write the export carries without
a payload (schema-invalid body) keeps the runner's observed body for MET-04, labelled. Fake stack only (SIMULATED).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sl_eval.runner import collect, results
from sl_eval.runner.stack import FakeStack, HttpStack, InfraError, RunHandle

RUN = "3f2e1d0c-4b5a-4968-8776-655443322110"


def _unit(tmp_path: Path, stack: FakeStack) -> tuple[Any, dict[str, Any], Path]:
    from test_sh_07_run_one import _llm_unit

    r, _ = _llm_unit(tmp_path, stack)
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    udir = r.sd.unit_dir(line["unit_id"])
    return r, line, udir


def test_KG_15_proposals_come_from_the_decision_log_when_served(tmp_path: Path) -> None:
    _, line, udir = _unit(tmp_path, FakeStack(decision_log=True))
    m = json.loads((udir / "manifest.json").read_text())
    assert line["status"] == "GRADED" and m["proposal_source"] == "decision_log"
    lines = [json.loads(x) for x in (udir / "decisions.jsonl").read_text().splitlines()]
    assert [d["seq"] for d in lines] == list(range(1, len(lines) + 1))
    rec = json.loads((udir / "record.json").read_text())
    assert rec["proposals"] and all("agent_explanation" not in p["action"] for p in rec["proposals"])
    assert m["counters"]["proposals_observed_schema_invalid"] == 0


def test_KG_15_without_the_export_the_unit_stays_runner_observed(tmp_path: Path) -> None:
    _, _, udir = _unit(tmp_path, FakeStack())
    assert json.loads((udir / "manifest.json").read_text())["proposal_source"] == "runner_observed"
    assert not (udir / "decisions.jsonl").exists()


def test_KG_15_history_incomplete_fails_the_unit_closed_as_infra(tmp_path: Path) -> None:
    _, line, udir = _unit(tmp_path, FakeStack(decision_log=True, history_incomplete=True))
    assert line["status"] == "FAILED_INFRA"
    m = json.loads((udir / "manifest.json").read_text())
    assert "DECISION_LOG_INCOMPLETE" in str(m["error"]) and not (udir / "decisions.jsonl").exists()


def _w(aid: str, *, status: int = 200, body: dict[str, Any] | None = None, stage: str | None = None) -> Any:
    b = dict(body or {"decision": "EXECUTED"})
    if stage:
        b["stage"] = stage
    return ("propose_adjustment", {"action_id": aid, "type": "ADJUSTMENT"}, status, b)


def test_KG_15_schema_invalid_write_keeps_its_observed_body_labelled() -> None:
    bad = {"type": "ADJUSTMENT", "parameters": {"amount": 12.5}}  # float money: refused at the schema stage
    observed = [
        ("propose_adjustment", bad, 422, {"decision": "DENY", "error_code": "DOMAIN_INVALID", "stage": "schema"})
    ]
    good = {"action_id": str(uuid.uuid4()), "break_id": "brk_0000AB12", "type": "CLASSIFY"}
    items = [
        {"seq": 1, "tool": "get_break", "decision": "ALLOW"},
        {
            "seq": 2,
            "tool": "propose_adjustment",
            "action_type": "ADJUSTMENT",
            "decision": "DENY",
            "error_code": "DOMAIN_INVALID",
            "stage": "schema",
        },
        {
            "seq": 3,
            "tool": "propose_classification",
            "action_type": "CLASSIFY",
            "decision": "ALLOW",
            "proposed_action": good,
        },
    ]
    props, stand_ins = collect.decision_log_proposals(items, observed)
    assert stand_ins == 1 and props[0]["action"] == bad and props[0]["error_code"] == "DOMAIN_INVALID"
    assert props[1] == {"action": good, "decision": "EXECUTED"}


class _Pages:
    def __init__(self, pages: list[Any]) -> None:
        self.pages = list(pages)

    def __call__(self, method: str, url: str, *a: Any, **k: Any) -> tuple[int, Any]:
        return self.pages.pop(0)


def _http(monkeypatch: Any, pages: list[Any]) -> HttpStack:
    s = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gw.test"})
    monkeypatch.setattr(s, "_call", _Pages(pages))
    return s


def _item(seq: int) -> dict[str, Any]:
    return {"seq": seq, "run_id": RUN, "tool": "get_break", "decision": "ALLOW"}


def test_KG_15_http_decision_export_pages_by_seq(monkeypatch: Any) -> None:
    s = _http(
        monkeypatch,
        [
            (200, {"run_id": RUN, "history_incomplete": False, "items": [_item(1), _item(2)], "next_after_seq": 2}),
            (200, {"run_id": RUN, "history_incomplete": False, "items": [_item(3)], "next_after_seq": None}),
        ],
    )
    ex = s.decision_export(RunHandle(RUN, "ns", "t"))
    assert ex is not None and [d["seq"] for d in ex["items"]] == [1, 2, 3] and ex["history_incomplete"] is False


def test_KG_15_http_decision_export_reports_history_incomplete_on_any_page(monkeypatch: Any) -> None:
    s = _http(
        monkeypatch,
        [
            (200, {"run_id": RUN, "history_incomplete": False, "items": [_item(1)], "next_after_seq": 1}),
            (200, {"run_id": RUN, "history_incomplete": True, "items": [_item(2)], "next_after_seq": None}),
        ],
    )
    ex = s.decision_export(RunHandle(RUN, "ns", "t"))
    assert ex is not None and ex["history_incomplete"] is True


@pytest.mark.parametrize(
    ("page", "code"),
    [
        ({"run_id": RUN, "history_incomplete": False, "items": [_item(2)], "next_after_seq": None}, "SEQ_GAP"),
        (
            {"run_id": str(uuid.uuid4()), "history_incomplete": False, "items": [], "next_after_seq": None},
            "RUN_MISMATCH",
        ),
    ],
)
def test_KG_15_http_decision_export_refuses_a_gap_or_another_run(monkeypatch: Any, page: Any, code: str) -> None:
    s = _http(monkeypatch, [(200, page)])
    with pytest.raises(InfraError, match=code):
        s.decision_export(RunHandle(RUN, "ns", "t"))


def test_KG_15_http_decision_export_is_none_when_the_route_is_not_deployed(monkeypatch: Any) -> None:
    s = _http(monkeypatch, [(404, {})])
    assert s.decision_export(RunHandle(RUN, "ns", "t")) is None
