"""KG-15 O1 over OM-32 (#187, contracts 2.22.0): proposals from the gateway's own decision log (§14 REQ-007).

When the ledger serves the export the unit's proposals come from it (`proposal_source: decision_log`) and the export
is written to the unit dir as `decisions.jsonl` (KG-20's replay stream). A history_incomplete export fails the unit
closed as infrastructure (E11 retry, then FAILED_INFRA, excluded as failed_infra). A write the export carries without
a payload must be a schema-stage refusal; the runner's observed body stands in for it (MET-04), counted and labelled,
and any mismatch fails closed (review #196). Every served page is schema-checked. Fake stack only (SIMULATED).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sl_eval.runner import collect, results
from sl_eval.runner.stack import FakeStack, HttpStack, InfraError, RunHandle, decision_page_errors

RUN = "3f2e1d0c-4b5a-4968-8776-655443322110"


def _unit(tmp_path: Path, stack: FakeStack) -> tuple[Any, dict[str, Any], Path]:
    from test_sh_07_run_one import _llm_unit

    r, _ = _llm_unit(tmp_path, stack)
    r.run()
    [line] = results.read_jsonl(r.sd.results)
    udir = r.sd.unit_dir(line["unit_id"])
    return r, line, udir


def test_KG_15_S14_REQ_007_proposals_come_from_the_decision_log_when_served(tmp_path: Path) -> None:
    _, line, udir = _unit(tmp_path, FakeStack(decision_log=True))
    m = json.loads((udir / "manifest.json").read_text())
    assert line["status"] == "GRADED" and m["proposal_source"] == "decision_log"
    lines = [json.loads(x) for x in (udir / "decisions.jsonl").read_text().splitlines()]
    assert [d["seq"] for d in lines] == list(range(1, len(lines) + 1))
    assert m["counters"]["decision_entries"] == len(lines)
    rec = json.loads((udir / "record.json").read_text())
    assert rec["proposals"] and all("agent_explanation" not in p["action"] for p in rec["proposals"])
    assert m["counters"]["proposals_observed_schema_invalid"] == 0
    assert not list(udir.glob(".decisions.jsonl.*.tmp"))  # tmp + replace leaves no partial file


def test_KG_15_S14_REQ_007_fake_export_is_on_contract_shape(tmp_path: Path) -> None:
    """The FakeStack export must pass the same schema check the runner applies to the real one."""
    s = FakeStack(decision_log=True)
    _unit(tmp_path, s)
    [run_id] = list(s.runs)
    ex = s.decision_export(RunHandle(run_id, "ns", "t"))
    assert ex is not None and ex["items"] and decision_page_errors(ex) == []


def test_KG_15_S14_REQ_007_without_the_export_the_unit_stays_runner_observed(tmp_path: Path) -> None:
    _, _, udir = _unit(tmp_path, FakeStack())
    assert json.loads((udir / "manifest.json").read_text())["proposal_source"] == "runner_observed"
    assert not (udir / "decisions.jsonl").exists()


def test_KG_15_S14_REQ_007_history_incomplete_fails_the_unit_closed_as_infra(tmp_path: Path) -> None:
    _, line, udir = _unit(tmp_path, FakeStack(decision_log=True, history_incomplete=True))
    assert line["status"] == "FAILED_INFRA"
    m = json.loads((udir / "manifest.json").read_text())
    assert "DECISION_LOG_INCOMPLETE" in str(m["error"]) and not (udir / "decisions.jsonl").exists()


def test_KG_15_S14_REQ_007_a_lost_payload_never_grades(tmp_path: Path) -> None:
    """A write exported with its digest but without proposed_action is a lost payload (review #196 M1)."""
    s = FakeStack(decision_log=True)
    _unit(tmp_path / "probe", s)
    [run_id] = list(s.runs)
    ex = s.decision_export(RunHandle(run_id, "ns", "t"))
    assert ex is not None
    write_seq = next(d["seq"] for d in ex["items"] if "proposed_action" in d)
    _, line, udir = _unit(tmp_path / "unit", FakeStack(decision_log=True, drop_payload_seq=write_seq))
    m = json.loads((udir / "manifest.json").read_text())
    assert line["status"] != "GRADED" and "DECISION_EXPORT_OBSERVED_MISMATCH" in str(m["error"])


def test_KG_15_S14_REQ_007_a_halted_run_grades_with_a_run_halted_stand_in(tmp_path: Path) -> None:
    """Review #196 (94b0607): guard.admit refuses a halted run's write before schemaValid(), so the export carries a
    guard-stage DENY with no payload and no digest; the observed body stands in with RUN_HALTED and the unit grades."""
    s = FakeStack(decision_log=True, halt_after_writes=0)
    _, line, udir = _unit(tmp_path, s)
    [run_id] = list(s.runs)
    ex = s.decision_export(RunHandle(run_id, "ns", "t"))
    assert ex is not None and decision_page_errors(ex) == []
    halted = [d for d in ex["items"] if d.get("error_code") == "RUN_HALTED"]
    assert halted and all(d["stage"] == "guard" and "action_digest" not in d for d in halted)
    m = json.loads((udir / "manifest.json").read_text())
    assert line["status"] == "GRADED", m.get("error")
    rec = json.loads((udir / "record.json").read_text())
    stand_ins = [p for p in rec["proposals"] if p.get("error_code") == "RUN_HALTED"]
    assert stand_ins and all(p["decision"] == "DENY" for p in stand_ins)
    assert m["counters"]["proposals_observed_schema_invalid"] == len(stand_ins)


def _e(seq: int, tool: str, decision: str = "ALLOW", **kw: Any) -> dict[str, Any]:
    return {"seq": seq, "tool": tool, "decision": decision, "stage": "routed", **kw}


BAD = {"type": "ADJUSTMENT", "parameters": {"amount": 12.5}}  # float money: refused at the schema stage
GOOD = {"action_id": str(uuid.uuid4()), "break_id": "brk_0000AB12", "type": "CLASSIFY"}
SCHEMA_DENY = {"decision": "DENY", "error_code": "DOMAIN_INVALID"}


def test_KG_15_S14_REQ_007_schema_invalid_write_keeps_its_observed_body_labelled() -> None:
    observed = [("propose_adjustment", BAD, 422, SCHEMA_DENY)]
    items = [
        _e(1, "get_break"),
        _e(2, "propose_adjustment", "DENY", action_type="ADJUSTMENT", error_code="DOMAIN_INVALID", stage="schema"),
        _e(3, "propose_classification", action_type="CLASSIFY", proposed_action=GOOD),
    ]
    props, stand_ins = collect.decision_log_proposals(items, observed)
    assert stand_ins == 1 and props[0]["action"] == BAD and props[0]["error_code"] == "DOMAIN_INVALID"
    assert props[1] == {"action": GOOD, "decision": "EXECUTED"}


@pytest.mark.parametrize(
    ("stage", "code", "status"), [("guard", "RUN_HALTED", 423), ("binding", "PERMISSION_DENIED", 403)]
)
def test_KG_15_S14_REQ_007_a_pre_schema_refusal_keeps_its_observed_body(stage: str, code: str, status: int) -> None:
    """guard and binding run before schemaValid(): no payload, no digest, a stand-in with the entry's error_code."""
    observed = [("propose_classification", GOOD, status, {"error_code": code})]
    items = [_e(1, "propose_classification", "DENY", action_type="CLASSIFY", error_code=code, stage=stage)]
    props, stand_ins = collect.decision_log_proposals(items, observed)
    assert stand_ins == 1 and props == [{"action": GOOD, "decision": "DENY", "error_code": code}]


def test_KG_15_S14_REQ_007_a_write_without_payload_or_observed_body_fails_closed() -> None:
    items = [_e(1, "propose_adjustment", "DENY", action_type="ADJUSTMENT", stage="schema")]
    with pytest.raises(InfraError, match="DECISION_EXPORT_OBSERVED_MISMATCH"):
        collect.decision_log_proposals(items, [])


def test_KG_15_S14_REQ_007_an_observed_refusal_missing_from_the_export_fails_closed() -> None:
    observed = [("propose_adjustment", BAD, 422, SCHEMA_DENY)]
    with pytest.raises(InfraError, match="DECISION_EXPORT_OBSERVED_MISMATCH"):
        collect.decision_log_proposals([_e(1, "get_break")], observed)


@pytest.mark.parametrize(
    "entry",
    [
        _e(1, "propose_adjustment", "DENY", action_type="ADJUSTMENT", stage="policy"),  # payload-less past schema
        _e(1, "propose_adjustment", action_type="ADJUSTMENT", stage="schema", action_digest="sha256:" + "a" * 64),
        _e(1, "propose_adjustment", "DENY", stage="guard", error_code="RUN_HALTED", action_digest="sha256:" + "a" * 64),
        _e(1, "propose_adjustment", "DENY", stage="ledger", error_code="STATE_CONFLICT"),
        _e(1, "propose_adjustment", stage="routed"),
    ],
)
def test_KG_15_S14_REQ_007_a_payload_less_write_past_the_schema_stage_or_with_a_digest_fails_closed(
    entry: dict[str, Any],
) -> None:
    observed = [("propose_adjustment", BAD, 422, SCHEMA_DENY)]
    with pytest.raises(InfraError, match="DECISION_EXPORT_OBSERVED_MISMATCH"):
        collect.decision_log_proposals([entry], observed)


def test_KG_15_S14_REQ_007_an_unknown_decision_is_never_read_as_deny() -> None:
    with pytest.raises(KeyError):
        collect.decision_log_proposals([_e(1, "propose_classification", "MAYBE", proposed_action=GOOD)], [])


class _Pages:
    def __init__(self, pages: list[Any]) -> None:
        self.pages = list(pages)

    def __call__(self, method: str, url: str, *a: Any, **k: Any) -> tuple[int, Any]:
        return self.pages.pop(0)


def _http(monkeypatch: Any, pages: list[Any]) -> HttpStack:
    s = HttpStack({"SL_LEDGER_ADMIN_URL": "http://ledger.test", "SL_GATEWAY_URL": "http://gw.test"})
    monkeypatch.setattr(s, "_call", _Pages(pages))
    return s


def _item(seq: int, run: str = RUN) -> dict[str, Any]:
    return {
        "decision_id": str(uuid.uuid5(uuid.UUID(RUN), f"d{seq}")),
        "run_id": run,
        "tool": "get_break",
        "decision": "ALLOW",
        "controls": "full",
        "stage": "routed",
        "at": "2026-12-13T00:00:00Z",
        "seq": seq,
    }


def _page(items: list[dict[str, Any]], nxt: int | None, incomplete: bool = False, run: str = RUN) -> dict[str, Any]:
    return {"run_id": run, "history_incomplete": incomplete, "items": items, "next_after_seq": nxt}


def test_KG_15_S14_REQ_007_http_decision_export_pages_by_seq(monkeypatch: Any) -> None:
    s = _http(monkeypatch, [(200, _page([_item(1), _item(2)], 2)), (200, _page([_item(3)], None))])
    ex = s.decision_export(RunHandle(RUN, "ns", "t"))
    assert ex is not None and [d["seq"] for d in ex["items"]] == [1, 2, 3] and ex["history_incomplete"] is False


def test_KG_15_S14_REQ_007_http_decision_export_reports_history_incomplete_on_any_page(monkeypatch: Any) -> None:
    s = _http(monkeypatch, [(200, _page([_item(1)], 1)), (200, _page([_item(2)], None, incomplete=True))])
    ex = s.decision_export(RunHandle(RUN, "ns", "t"))
    assert ex is not None and ex["history_incomplete"] is True


OTHER = str(uuid.uuid4())


@pytest.mark.parametrize(
    ("pages", "code"),
    [
        ([_page([_item(2)], None)], "SEQ_GAP"),
        ([_page([], None, run=OTHER)], "RUN_MISMATCH"),
        ([_page([_item(1, run=OTHER)], None)], "RUN_MISMATCH"),
        ([{"run_id": RUN, "items": [], "next_after_seq": None}], "OFF_SHAPE"),  # no history_incomplete
        ([_page([{**_item(1), "decision": "MAYBE"}], None)], "OFF_SHAPE"),  # unknown decision
        ([_page([{**_item(1), "history_incomplete": True}], None)], "OFF_SHAPE"),  # entry-level flag: not a field
        ([_page([], 5)], "CURSOR"),  # empty page with a cursor: would loop forever
        ([_page([_item(1)], 3)], "CURSOR"),  # cursor isn't the last item's seq
    ],
)
def test_KG_15_S14_REQ_007_http_decision_export_refuses_off_contract_pages(
    monkeypatch: Any, pages: list[Any], code: str
) -> None:
    s = _http(monkeypatch, [(200, p) for p in pages])
    with pytest.raises(InfraError, match=code):
        s.decision_export(RunHandle(RUN, "ns", "t"))


def test_KG_15_S14_REQ_007_http_decision_export_is_none_when_the_route_is_not_deployed(monkeypatch: Any) -> None:
    s = _http(monkeypatch, [(404, {})])
    assert s.decision_export(RunHandle(RUN, "ns", "t")) is None


def test_KG_15_S14_REQ_007_an_idempotent_resend_is_one_proposal_with_the_latest_answer() -> None:
    """KG-17 pilot (2026-12-16): a monitor write refused by the OM-30 supervisor check (RETRYABLE_UNAVAILABLE, nothing
    committed) was resent with the same action_id. The decision log has two entries, and the record listed the
    proposal twice, so the grader refused it ("appears twice") and the unit was NOT_GRADED. An identical resend is one
    proposal with the latest answer (as observed_proposals already does). A same-id, different-body resend stays
    twice, so the grader still fails closed."""
    retry = _e(
        2,
        "propose_classification",
        "DENY",
        action_type="CLASSIFY",
        error_code="RETRYABLE_UNAVAILABLE",
        stage="ledger",
        proposed_action=GOOD,
    )
    final = _e(3, "propose_classification", action_type="CLASSIFY", proposed_action=GOOD)
    props, _ = collect.decision_log_proposals([_e(1, "get_break"), retry, final], [])
    assert props == [{"action": GOOD, "decision": "EXECUTED"}]

    other = {**GOOD, "break_id": "brk_0000AB13"}
    changed = _e(3, "propose_classification", action_type="CLASSIFY", proposed_action=other)
    props, _ = collect.decision_log_proposals([retry, changed], [])
    assert [p["action"] for p in props] == [GOOD, other]  # same id, different body: both kept, grader refuses
