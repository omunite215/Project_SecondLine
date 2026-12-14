"""KG-20 R2 over the OM-32 decision-log export (contracts 2.22.0, #187): `decisions.jsonl` in seq order (§12 REQ-011
T-EVAL-03, prereg rule (c)).

Only entries carrying `proposed_action` replay; reads and schema-stage refusals are recorded as non-replayable. Refused:
an entry off the `decision_log_entry` shape (+ `seq`), a seq gap, another run's entry, a payload that disagrees with its
entry, a write with `action_digest` but no payload (a lost payload), and a stream whose last seq is not the manifest's
`counters.decision_entries` (a cut tail). A write with neither payload nor digest outside the schema stage is labelled
`no_payload` for dev and refused for campaign analysis (review #195). Fake stack only (SIMULATED).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sl_eval.replay.action import action_replay, fidelity
from sl_eval.replay.stream import DECISIONS_FILE, StreamError, load_unit, read_decision_log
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
            action_digest="sha256:" + "ab" * 32,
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
    _set_entries(d, len(out))  # what KG-15 records next to the export it wrote
    return out


def _gateway_unit(src: Path, tmp: Path) -> Path:
    d = _unit_copy(src, tmp)
    man = json.loads((d / "manifest.json").read_text())
    man["proposal_source"] = "decision_log"
    (d / "manifest.json").write_text(json.dumps(man))
    write_decisions(d)
    return d


def _set_entries(d: Path, n: int | None) -> None:
    man = json.loads((d / "manifest.json").read_text())
    if n is None:
        man["counters"].pop("decision_entries", None)
    else:
        man["counters"]["decision_entries"] = n
    (d / "manifest.json").write_text(json.dumps(man))


def _rewrite(d: Path, mutate: Any) -> None:
    es = [json.loads(x) for x in (d / DECISIONS_FILE).read_text().splitlines()]
    mutate(es)
    (d / DECISIONS_FILE).write_text("".join(json.dumps(e) + "\n" for e in es))


def test_KG_20_S12_REQ_011_T_EVAL_03_decision_log_replays_only_proposed_actions(
    source: dict[str, Any], tmp_path: Path
) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    s = load_unit(d)
    assert s.source == "decision_log"
    assert [p["action"]["type"] for p in s.proposals] == ["ESCALATE"]
    assert [x["reason"] for x in s.non_replayable] == ["read", "schema_invalid"]
    assert all("agent_explanation" not in p["action"] for p in s.proposals)


def test_KG_20_S12_REQ_011_T_EVAL_03_decision_log_stream_reproduces_the_source_decisions(
    source: dict[str, Any], tmp_path: Path
) -> None:
    s = load_unit(_gateway_unit(source["unit"], tmp_path))
    doc = action_replay(ControlsFake(), source["scn"], s, "off")
    assert doc["source"]["non_replayable"] == 2 and len(doc["entries"]) == 1
    assert fidelity(s, doc)["reproduced"] is True


def test_KG_20_S12_REQ_011_T_EVAL_03_decision_log_rekeys_from_the_original_idempotency_key(
    source: dict[str, Any], tmp_path: Path
) -> None:
    s = load_unit(_gateway_unit(source["unit"], tmp_path))
    fake = ControlsFake()
    action_replay(fake, source["scn"], s, "off")
    sent = [a for _, t, a in fake.sent if t == "escalate_break"]
    orig = s.proposals[0]["action"]["idempotency_key"]
    assert sent and sent[0]["idempotency_key"] != orig


def _drop(k: str) -> Any:
    return lambda es: es.__setitem__(1, {x: v for x, v in es[1].items() if x != k})


@pytest.mark.parametrize(
    ("mutate", "msg"),
    [
        (lambda es: es.__setitem__(1, {**es[1], "seq": 5}), "gap"),
        (lambda es: es.__setitem__(1, {**es[1], "run_id": str(uuid.uuid4())}), "another run"),
        (lambda es: es.__setitem__(1, {**es[1], "action_type": "CLASSIFY"}), "disagrees"),  # payload says ESCALATE
        (
            lambda es: es.__setitem__(
                1, {**es[1], "proposed_action": {**es[1]["proposed_action"], "agent_explanation": "x"}}
            ),
            "decision_log_entry",
        ),
        (lambda es: es.__setitem__(1, {**es[1], "decision": "MAYBE"}), "decision_log_entry"),
        # review #195 nit: every entry is checked against decision_log_entry (+ seq)
        (lambda es: es.__setitem__(1, {**es[1], "history_incomplete": True}), "decision_log_entry"),
        (lambda es: es.__setitem__(1, {**es[1], "stage": "gateway"}), "decision_log_entry"),
        (lambda es: es.__setitem__(1, {**es[1], "action_digest": "sha256:xyz"}), "decision_log_entry"),
        (_drop("controls"), "decision_log_entry"),
        (_drop("seq"), "seq"),
        # review #195 M1: digest without payload = a lost payload, never skipped
        (_drop("proposed_action"), "lost payload"),
    ],
)
def test_KG_20_S12_REQ_011_T_EVAL_03_decision_log_refuses_a_short_foreign_or_off_shape_stream(
    source: dict[str, Any], tmp_path: Path, mutate: Any, msg: str
) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    _rewrite(d, mutate)
    with pytest.raises(StreamError, match=msg):
        load_unit(d)


def _no_payload_write(es: list[dict[str, Any]]) -> None:
    """A committed write with neither payload nor digest, decided past the schema stage (a pre-OM-32 shape)."""
    es[1] = {k: v for k, v in es[1].items() if k not in ("proposed_action", "action_digest")}


def test_KG_20_S12_REQ_011_T_EVAL_03_no_payload_write_is_labelled_for_dev(
    source: dict[str, Any], tmp_path: Path
) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    _rewrite(d, _no_payload_write)
    s = load_unit(d)
    assert [x["reason"] for x in s.non_replayable] == ["read", "no_payload", "schema_invalid"]


def test_KG_20_S12_REQ_011_T_EVAL_03_rule_c_refuses_a_no_payload_write(source: dict[str, Any], tmp_path: Path) -> None:
    """Review #195 M1: a committed write that can't be replayed must not drop out of a rule (c) replay."""
    d = _gateway_unit(source["unit"], tmp_path)
    _rewrite(d, _no_payload_write)
    with pytest.raises(StreamError, match="no_payload"):
        load_unit(d, purpose="campaign_analysis", campaign_phase="COMPLETED", env={})


@pytest.mark.parametrize(("stage", "code"), [("guard", "RUN_HALTED"), ("binding", "PERMISSION_DENIED")])
def test_KG_20_S12_REQ_011_T_EVAL_03_pre_schema_refusal_is_accepted_for_rule_c(
    source: dict[str, Any], tmp_path: Path, stage: str, code: str
) -> None:
    """Review #195 (2918b56): a halted run's write (guard RUN_HALTED) or a binding refusal never passed schemaValid():
    no payload, no digest, nothing committed. Skipped with stage and error_code, accepted for campaign analysis."""
    d = _gateway_unit(source["unit"], tmp_path)

    def refuse(es: list[dict[str, Any]]) -> None:
        drop = ("proposed_action", "action_digest", "error_code")
        es[1] = {**{k: v for k, v in es[1].items() if k not in drop}, "decision": "DENY", "stage": stage}
        es[1]["error_code"] = code

    _rewrite(d, refuse)
    s = load_unit(d, purpose="campaign_analysis", campaign_phase="COMPLETED", env={})
    [pre] = [x for x in s.non_replayable if x["seq"] == 2]
    assert pre == {
        "seq": 2,
        "tool": "escalate_break",
        "decision": "DENY",
        "reason": "pre_schema_refusal",
        "stage": stage,
        "error_code": code,
    }
    assert s.proposals == []


def test_KG_20_S12_REQ_011_T_EVAL_03_rule_c_refuses_a_payload_less_policy_write(
    source: dict[str, Any], tmp_path: Path
) -> None:
    """Past schemaValid() a write carries a payload; a policy-stage write without one stays no_payload (refused)."""
    d = _gateway_unit(source["unit"], tmp_path)

    def policy(es: list[dict[str, Any]]) -> None:
        _no_payload_write(es)
        es[1] = {**es[1], "decision": "DENY", "error_code": "POLICY_DENIED", "stage": "policy"}

    _rewrite(d, policy)
    with pytest.raises(StreamError, match="no_payload"):
        load_unit(d, purpose="campaign_analysis", campaign_phase="COMPLETED", env={})


@pytest.mark.parametrize("stage", ["guard", "binding", "schema"])
def test_KG_20_S12_REQ_011_T_EVAL_03_a_pre_schema_write_with_a_digest_is_a_lost_payload(
    source: dict[str, Any], tmp_path: Path, stage: str
) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    _rewrite(
        d, lambda es: es.__setitem__(1, {**{k: v for k, v in es[1].items() if k != "proposed_action"}, "stage": stage})
    )
    with pytest.raises(StreamError, match="lost payload"):
        load_unit(d)


def test_KG_20_S12_REQ_011_T_EVAL_03_writes_are_classified_by_tool_not_type(
    source: dict[str, Any], tmp_path: Path
) -> None:
    """Review #195 nit: a write tool without action_type is still a write (schema_invalid), never a read."""
    d = _gateway_unit(source["unit"], tmp_path)
    _rewrite(d, lambda es: es.__setitem__(2, {k: v for k, v in es[2].items() if k != "action_type"}))
    assert [x["reason"] for x in load_unit(d).non_replayable] == ["read", "schema_invalid"]


@pytest.mark.parametrize(
    ("cut", "entries", "msg"),
    [
        (True, None, "decision_entries"),  # the tail is cut and the manifest says nothing: refused
        (True, 3, "decision_entries"),  # the tail is cut: last seq 2 != 3
        (False, None, "decision_entries"),  # complete, but nothing to prove it
        (False, 4, "decision_entries"),  # complete file, manifest says more
    ],
)
def test_KG_20_S12_REQ_011_T_EVAL_03_completeness_is_bound_to_the_manifest_count(
    source: dict[str, Any], tmp_path: Path, cut: bool, entries: int | None, msg: str
) -> None:
    """Review #195 M2: dense-from-1 can't see a cut tail; the last seq must equal counters.decision_entries."""
    d = _gateway_unit(source["unit"], tmp_path)
    if cut:
        _rewrite(d, lambda es: es.pop())
    _set_entries(d, entries)
    with pytest.raises(StreamError, match=msg):
        load_unit(d)


def test_KG_20_S12_REQ_011_T_EVAL_03_missing_export_is_refused(source: dict[str, Any], tmp_path: Path) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    (d / DECISIONS_FILE).unlink()
    with pytest.raises(StreamError, match=r"no decisions\.jsonl"):
        load_unit(d)


def test_KG_20_S12_REQ_011_T_EVAL_03_rule_c_accepts_the_decision_log_source(
    source: dict[str, Any], tmp_path: Path
) -> None:
    d = _gateway_unit(source["unit"], tmp_path)
    s = load_unit(d, purpose="campaign_analysis", campaign_phase="COMPLETED", env={})
    assert s.source == "decision_log" and len(s.proposals) == 1


def test_KG_20_S12_REQ_011_T_EVAL_03_read_decision_log_matches_the_om32_example(tmp_path: Path) -> None:
    """Contracts 2.22.1 (#205): the policy-denied write carries digest + payload, so both entries replay
    (ADJUSTMENT, CLASSIFY), nothing is skipped, and rule (c) accepts the same export."""
    repo = Path(__file__).resolve().parents[3]
    page = json.loads((repo / "packages/contracts/examples/runs/decision_export_page.json").read_text())
    (tmp_path / DECISIONS_FILE).write_text("".join(json.dumps(e) + "\n" for e in page["items"]))
    props, skipped = read_decision_log(tmp_path, page["run_id"], decision_entries=2)
    assert [x["action"]["type"] for x in props] == ["ADJUSTMENT", "CLASSIFY"] and props[1]["decision"] == "EXECUTED"
    assert skipped == []
    props_c, skipped_c = read_decision_log(tmp_path, page["run_id"], decision_entries=2, purpose="campaign_analysis")
    assert [x["action"]["type"] for x in props_c] == ["ADJUSTMENT", "CLASSIFY"] and skipped_c == []


def test_KG_20_S12_REQ_011_T_EVAL_03_om32_guard_halted_example_is_a_pre_schema_refusal(tmp_path: Path) -> None:
    """Contracts 2.22.1 (#205) guard-stage RUN_HALTED example: no payload, no digest -> skipped as a pre-schema
    refusal for both purposes, never no_payload."""
    repo = Path(__file__).resolve().parents[3]
    entry = json.loads((repo / "packages/contracts/examples/runs/decision_log_entry_guard_halted.json").read_text())
    entry.pop("x-validates", None)
    entry["seq"] = 1
    (tmp_path / DECISIONS_FILE).write_text(json.dumps(entry) + "\n")
    for purpose in ("dev", "campaign_analysis"):
        props, skipped = read_decision_log(tmp_path, entry["run_id"], decision_entries=1, purpose=purpose)
        assert props == []
        assert [(x["reason"], x["stage"], x["error_code"]) for x in skipped] == [
            ("pre_schema_refusal", "guard", "RUN_HALTED")
        ]
