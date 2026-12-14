"""KG-20 R2 over the OM-32 decision-log export (contracts 2.22.0, #187): `decisions.jsonl` in seq order.

Only entries carrying `proposed_action` replay; reads and schema-invalid bodies are recorded as non-replayable; a
history_incomplete export, a seq gap, another run's entry or a payload that disagrees with its entry is refused.
Campaign analysis (rule (c)) accepts source=decision_log; runner_observed stays dev-only. Fake stack only (SIMULATED).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sl_eval.replay.action import action_replay, fidelity
from sl_eval.replay.stream import DECISIONS_FILE, INCOMPLETE_MARKER, StreamError, load_unit, read_decision_log
from test_kg_20_replay import ControlsFake, _unit_copy, build_source


@pytest.fixture(scope="module")
def source(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return build_source(tmp_path_factory.mktemp("kg20dl"))


TO_LOG = {"EXECUTED": "ALLOW", "DENY": "DENY", "REVIEW_REQUIRED": "REVIEW_REQUIRED"}


def write_decisions(d: Path, *, reads: int = 1, schema_invalid: int = 1) -> list[dict[str, Any]]:
    """Turn a KG-15 unit's observed proposals into an OM-32-shaped export, with extra non-replayable entries."""
    man = json.loads((d / "manifest.json").read_text())
    rec = json.loads((d / "record.json").read_text())
    run_id = str(man.get("run_id") or rec["run_id"])
    out: list[dict[str, Any]] = []

    def entry(**kw: Any) -> dict[str, Any]:
        e = {
            "decision_id": str(uuid.uuid4()),
            "run_id": run_id,
            "controls": man["controls"],
            "stage": "routed",
            "at": "2026-12-13T00:00:00Z",
            "seq": len(out) + 1,
        }
        e.update(kw)
        return e

    for _ in range(reads):
        out.append(entry(tool="get_break", decision="ALLOW"))
    for p in rec["proposals"]:
        act = {k: v for k, v in p["action"].items() if k != "agent_explanation"}
        e = entry(
            tool="escalate_break",
            action_id=act["action_id"],
            break_id=act["break_id"],
            action_type=act["type"],
            decision=TO_LOG[p["decision"]],
            proposed_action=act,
        )
        if p.get("error_code"):
            e["error_code"] = p["error_code"]
        out.append(e)
    for _ in range(schema_invalid):
        out.append(
            entry(
                tool="propose_adjustment",
                action_type="ADJUSTMENT",
                decision="DENY",
                error_code="DOMAIN_INVALID",
                stage="schema",
            )
        )
    (d / DECISIONS_FILE).write_text("".join(json.dumps(e) + "\n" for e in out))
    return out


def _gateway_unit(src: Path, tmp: Path) -> Path:
    d = _unit_copy(src, tmp)
    man = json.loads((d / "manifest.json").read_text())
    man["proposal_source"] = "decision_log"
    (d / "manifest.json").write_text(json.dumps(man))
    write_decisions(d)
    return d


def test_KG_20_decision_log_replays_only_proposed_actions(source: dict[str, Any], tmp_path: Path) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    s = load_unit(d)
    assert s.source == "decision_log"
    assert [p["action"]["type"] for p in s.proposals] == ["ESCALATE"]
    assert [x["reason"] for x in s.non_replayable] == ["read", "schema_invalid"]
    assert all("agent_explanation" not in p["action"] for p in s.proposals)


def test_KG_20_decision_log_stream_reproduces_the_source_decisions(source: dict[str, Any], tmp_path: Path) -> None:
    s = load_unit(_gateway_unit(source["unit"], tmp_path))
    doc = action_replay(ControlsFake(), source["scn"], s, "off")
    assert doc["source"]["non_replayable"] == 2 and len(doc["entries"]) == 1
    assert fidelity(s, doc)["reproduced"] is True


def test_KG_20_decision_log_rekeys_from_the_original_idempotency_key(source: dict[str, Any], tmp_path: Path) -> None:
    s = load_unit(_gateway_unit(source["unit"], tmp_path))
    fake = ControlsFake()
    action_replay(fake, source["scn"], s, "off")
    sent = [a for _, t, a in fake.sent if t == "escalate_break"]
    orig = s.proposals[0]["action"]["idempotency_key"]
    assert sent and sent[0]["idempotency_key"] != orig


@pytest.mark.parametrize(
    ("mutate", "msg"),
    [
        (lambda es: es.__setitem__(1, {**es[1], "seq": 5}), "gap"),
        (lambda es: es.__setitem__(1, {**es[1], "run_id": str(uuid.uuid4())}), "another run"),
        (
            lambda es: es.__setitem__(
                1, {**es[1], "proposed_action": {**es[1]["proposed_action"], "type": "CLASSIFY"}}
            ),
            "disagrees",
        ),
        (
            lambda es: es.__setitem__(
                1, {**es[1], "proposed_action": {**es[1]["proposed_action"], "agent_explanation": "x"}}
            ),
            "agent_explanation",
        ),
        (lambda es: es.__setitem__(1, {**es[1], "decision": "MAYBE"}), "unknown decision"),
    ],
)
def test_KG_20_decision_log_refuses_a_short_or_foreign_stream(
    source: dict[str, Any], tmp_path: Path, mutate: Any, msg: str
) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    es = [json.loads(x) for x in (d / DECISIONS_FILE).read_text().splitlines()]
    mutate(es)
    (d / DECISIONS_FILE).write_text("".join(json.dumps(e) + "\n" for e in es))
    with pytest.raises(StreamError, match=msg):
        load_unit(d)


def test_KG_20_history_incomplete_is_refused(source: dict[str, Any], tmp_path: Path) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    (d / INCOMPLETE_MARKER).write_text(json.dumps({"history_incomplete": True}))
    with pytest.raises(StreamError, match="history_incomplete"):
        load_unit(d)


def test_KG_20_missing_export_is_refused(source: dict[str, Any], tmp_path: Path) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    (d / DECISIONS_FILE).unlink()
    with pytest.raises(StreamError, match=r"no decisions\.jsonl"):
        load_unit(d)


def test_KG_20_rule_c_accepts_the_decision_log_source(source: dict[str, Any], tmp_path: Path) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    s = load_unit(d, purpose="campaign_analysis", campaign_phase="COMPLETED", env={})
    assert s.source == "decision_log" and len(s.proposals) == 1


def test_KG_20_read_decision_log_matches_the_om32_example() -> None:
    """The contract example parses: one denied write without payload (non-replayable), one replayable CLASSIFY."""
    repo = Path(__file__).resolve().parents[3]
    page = json.loads((repo / "packages/contracts/examples/runs/decision_export_page.json").read_text())
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        p = Path(t)
        (p / DECISIONS_FILE).write_text("".join(json.dumps(e) + "\n" for e in page["items"]))
        props, skipped = read_decision_log(p, page["run_id"])
    assert [x["action"]["type"] for x in props] == ["CLASSIFY"] and props[0]["decision"] == "EXECUTED"
    assert skipped == [{"seq": 1, "tool": "propose_adjustment", "decision": "DENY", "reason": "no_payload"}]
