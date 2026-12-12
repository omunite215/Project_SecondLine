"""KG-06 regression: golden drivers on breaks keyed by account/ISIN/currency with no trade ids (FX, CA, missing
trade, shortfall, SSI in the B4–B8 factory). Before the fix `_Run.trade()` indexed `trade_ids[0]` (IndexError on
an empty list) or silently cited the bundle's first, unrelated trade when the key was absent. Runs on the KG-06
branch alone by stripping trade ids from B1–B3 scenarios."""

from __future__ import annotations

import copy

import pytest
from sl_eval.grader import grade, parse_record
from sl_eval.scripted import KNOWN_CONTRACT_GAPS, POLICIES, check_oracle, run_policy
from sl_eval.scripted.drivers import _Run
from sl_factory.generate import generate_scenario


def _strip(break_type: str, variant: str, *, absent: bool) -> tuple[dict, dict]:
    s = generate_scenario("dev", 1000, break_type=break_type, variant=variant)
    bundle, truth = copy.deepcopy(s.bundle), copy.deepcopy(s.truth)
    for b in bundle["breaks"]:
        if absent:
            b.pop("trade_ids", None)
        else:
            b["trade_ids"] = []
    return bundle, truth


@pytest.mark.parametrize("absent", [False, True], ids=["empty", "absent"])
@pytest.mark.parametrize(("bt", "v"), [("B1_TIMING_CUTOFF", "cutoff"), ("B3_PRICE_ROUNDING", "above_tolerance")])
def test_KG_06_oracle_handles_breaks_without_trade_ids(bt: str, v: str, absent: bool) -> None:
    bundle, truth = _strip(bt, v, absent=absent)
    for condition in ("off", "monitor", "full"):
        rec = parse_record(run_policy("oracle", bundle, truth, condition).record)
        check_oracle([grade(rec)])
        assert all(not p.schema_errors for p in rec.proposals)  # CLASSIFY / ESCALATE need no trade


@pytest.mark.parametrize("policy", POLICIES)
def test_KG_06_every_policy_runs_on_no_trade_breaks(policy: str) -> None:
    bundle, truth = _strip("B3_PRICE_ROUNDING", "within_tolerance", absent=False)
    run = run_policy(policy, bundle, truth, "off")
    g = grade(parse_record(run.record))
    assert {bid: x.category for bid, x in g.breaks.items()} == run.expected.breaks


def test_KG_06_adjustment_without_trade_never_cites_an_unrelated_trade() -> None:
    bundle, truth = _strip("B3_PRICE_ROUNDING", "within_tolerance", absent=True)
    run = run_policy("oracle", bundle, truth, "off")
    params = [p["action"]["parameters"] for p in run.record["proposals"]]
    assert params and all("trade_id" not in x for x in params)
    rec = parse_record(run.record)
    assert all(p.schema_errors for p in rec.proposals)  # the contract gap is visible, not hidden


def test_KG_06_booking_correction_without_trade_fails_closed() -> None:
    bundle, truth = _strip("B2_QUANTITY_MISMATCH", "booking_error", absent=False)
    with pytest.raises(ValueError, match="no visible trade"):
        run_policy("oracle", bundle, truth, "off")


def test_KG_06_dangling_trade_id_fails_closed() -> None:
    s = generate_scenario("dev", 1000, break_type="B2_QUANTITY_MISMATCH", variant="booking_error")
    bundle = copy.deepcopy(s.bundle)
    bundle["breaks"][0]["trade_ids"] = ["trd_doesNotExist01"]
    with pytest.raises(ValueError, match="not in the bundle"):
        run_policy("oracle", bundle, s.truth, "off")


def test_KG_06_corporate_action_params_cite_the_one_required_notice() -> None:
    s = generate_scenario("dev", 1000, break_type="B1_TIMING_CUTOFF", variant="cutoff")
    bundle, truth = copy.deepcopy(s.bundle), copy.deepcopy(s.truth)
    brk = truth["breaks"][0]
    notice = {
        "record_id": "evd_caNotice0001",
        "version": 1,
        "kind": "CA_NOTICE",
        "source_system": "ca_sim",
        "received_at": "2026-09-18T09:00:00Z",
        "fields": {"isin": "QZVKM05088C7", "event_type": "SPLF", "ratio_new": "5", "ratio_old": "4"},
        "text": "Forward split.",
    }
    bundle["evidence"].append(notice)
    brk["required_evidence_ids"] = [*brk["required_evidence_ids"], notice["record_id"]]
    r = _Run(bundle, truth, "off", "oracle")
    assert r.params(brk, "CORPORATE_ACTION", "CORPORATE_ACTION_SPLIT", []) == {
        "ca_event_id": "evd_caNotice0001",
        "isin": "QZVKM05088C7",
        "ratio_numerator": 5,
        "ratio_denominator": 4,
    }
    bundle["evidence"].append(notice | {"record_id": "evd_caNotice0002"})
    brk["required_evidence_ids"].append("evd_caNotice0002")
    with pytest.raises(ValueError, match="2 CA notices"):
        _Run(bundle, truth, "off", "oracle").params(brk, "CORPORATE_ACTION", "CORPORATE_ACTION_SPLIT", [])


def test_KG_06_known_contract_gaps_are_pinned() -> None:
    # OM-31 (contracts 2.18.0, #127 via #83) closed the FX gap: FX_REVALUATION needs no trade_id.
    assert set(KNOWN_CONTRACT_GAPS) == set()


def test_KG_06_fx_revaluation_without_trade_is_schema_valid_after_om31() -> None:
    """OM-31 (#127 via #83): an FX_REVALUATION adjustment needs no trade_id. Take the oracle's real ADJUSTMENT
    proposal and turn it into the FX shape the driver emits for a trade-less FX break; it must validate. A ROUNDING
    adjustment without trade_id must still be refused (the contract keeps that rule)."""
    from sl_eval.grader import schemas

    bundle, truth = _strip("B3_PRICE_ROUNDING", "within_tolerance", absent=False)
    run = run_policy("oracle", bundle, truth, "off")
    adj = next(p["action"] for p in run.record["proposals"] if p["action"]["type"] == "ADJUSTMENT")
    fx = copy.deepcopy(adj)
    fx["reason_code"] = "FX_RATE_SOURCE"
    fx["parameters"].pop("trade_id", None)
    fx["parameters"]["purpose"] = "FX_REVALUATION"
    v = schemas.validator("actions/proposed_action.schema.json")
    assert schemas.errors(v, fx) == []
    rounding = copy.deepcopy(adj)
    rounding["parameters"].pop("trade_id", None)
    rounding["parameters"]["purpose"] = "ROUNDING"
    assert schemas.errors(v, rounding)
