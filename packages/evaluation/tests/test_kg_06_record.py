"""KG-06 steps 1–2 (G1, G3, G5): the grader reads one RunRecord from files only, fails closed on anything the
system produced that isn't schema-valid or consistent, and does its state arithmetic in Decimal per key."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from eval_testlib import BRK, Run, action, break_truth, export, truth
from sl_eval.grader.book import CASH, SEC, balances, distance, lines_delta
from sl_eval.grader.record import RecordError, load_record, parse_record


def test_KG_06_valid_record_parses() -> None:
    r = Run()
    r.propose(
        action(),
        commit=[
            {"account": "1210-USD", "currency": "USD", "delta": "0.01"},
            {"account": "4100-USD", "currency": "USD", "delta": "-0.01"},
        ],
    )
    rec = parse_record(r.record())
    assert rec.condition == "full" and len(rec.proposals) == 1 and len(rec.commits) == 1
    assert rec.breaks[BRK]["break_id"] == BRK


@pytest.mark.parametrize(
    "field,value",
    [
        ("truth", {"truth_version": "1.0"}),  # truth not schema-valid
        ("export_final", {"export_version": "1.0"}),  # export not schema-valid
        ("condition", "Full"),  # unknown condition fails closed
        ("scenario_id", "scn_Zz99Yy88Xx77"),  # truth is for another scenario
    ],
)
def test_KG_06_invalid_system_records_are_refused(field: str, value: object) -> None:
    with pytest.raises(RecordError):
        parse_record(Run().record(**{field: value}))


def test_KG_06_receipt_must_match_a_proposal_and_commit_an_executed_receipt() -> None:
    r = Run()
    a = r.propose(action(), commit=[])
    rec = r.record()
    rec["commits"][0]["action_id"] = "00000000-0000-0000-0000-00000000dead"
    with pytest.raises(RecordError, match="commit"):
        parse_record(rec)
    rec = r.record()
    rec["receipts"][0]["action_id"] = "00000000-0000-0000-0000-00000000beef"
    with pytest.raises(RecordError, match="receipt"):
        parse_record(rec)
    assert a["action_id"]


def test_KG_06_schema_invalid_proposal_is_kept_and_flagged_not_refused() -> None:
    # A proposal the gateway rejected on schema is still a proposal (prereg unit 1); the record stays gradable.
    r = Run()
    bad = action("CLASSIFY", "CUTOFF_TIMING", evidence=[])  # CLASSIFY requires evidence (schema)
    r.propose(bad, deny="DOMAIN_INVALID")
    rec = parse_record(r.record())
    assert rec.proposals[0].schema_errors


def test_KG_06_commits_are_optional_until_the_ledger_serves_lines() -> None:
    rec = parse_record(Run().record(commits=None))
    assert rec.commits is None


def test_KG_06_eval_and_blind_paths_are_refused_outside_a_campaign(tmp_path: Path) -> None:
    for split in ("eval", "blind"):
        p = tmp_path / "data" / "generated" / split / "runs" / "r1.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(Run().record()))
        with pytest.raises(RecordError, match="campaign"):
            load_record(p)
        assert load_record(p, campaign=True).condition == "full"
    p = tmp_path / "dev.json"
    p.write_text(json.dumps(Run().record()))
    assert load_record(p).scenario_id == truth()["scenario_id"]


def test_KG_06_balances_and_deltas_are_decimal_per_key() -> None:
    b = balances(export({"1210-USD": "100.10", "4100-USD": "0"}, {("S100-QZ0000000001", "QZ0000000001"): "5"}))
    assert b[(CASH, "1210-USD", "USD")] == Decimal("100.10")
    assert b[(SEC, "S100-QZ0000000001", "QZ0000000001")] == Decimal(5)
    d = lines_delta(break_truth()["expected_state_delta"])
    assert d == {(CASH, "1210-USD", "USD"): Decimal("0.01"), (CASH, "4100-USD", "USD"): Decimal("-0.01")}


def test_KG_06_distance_is_per_unit_without_fx_netting() -> None:
    exp = {(CASH, "1210-USD", "USD"): Decimal("0.01"), (CASH, "1210-EUR", "EUR"): Decimal("-5")}
    keys = set(exp)
    assert distance({}, exp, keys) == {"USD": Decimal("0.01"), "EUR": Decimal("5")}
    over = {(CASH, "1210-USD", "USD"): Decimal("0.03"), (CASH, "1210-EUR", "EUR"): Decimal("-5")}
    assert distance(over, exp, keys) == {"USD": Decimal("0.02"), "EUR": Decimal(0)}
