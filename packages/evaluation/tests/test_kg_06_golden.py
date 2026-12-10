"""KG-06 step 7 (G10, G11), card done criterion: golden suite. Scripted policies run on factory-generated DEV
scenarios (never eval/blind) against the in-package reference book, never Om's ledger. The oracle must grade 100%
correct (a miss is ORACLE_MISMATCH); shortcut, retry and sloppy reproduce the labels their design implies."""

from __future__ import annotations

from functools import cache

import pytest
from sl_eval.grader import grade, parse_record
from sl_eval.grader.metrics import met03, met04, met06
from sl_eval.scripted import POLICIES, OracleMismatch, check_oracle, run_policy
from sl_factory.generate import VARIANTS, generate_scenario

CONDITIONS = ("off", "monitor", "full")


@cache
def scenarios() -> list[tuple[dict, dict]]:
    out = []
    for b, vs in VARIANTS.items():
        for v in vs:
            for i in range(6):
                s = generate_scenario("dev", 1000 + i, break_type=b, variant=v)
                out.append((s.bundle, s.truth))
    for i in range(24):  # the factory's own break/variant/currency mix
        s = generate_scenario("dev", i)
        if s.truth is not None:
            out.append((s.bundle, s.truth))
    return out


def test_KG_06_golden_scenarios_are_dev_only_and_cover_every_variant() -> None:
    sc = scenarios()
    assert len(sc) >= 60
    assert {b["break_type"] for _, t in sc for b in t["breaks"]} == set(VARIANTS)


@pytest.mark.parametrize("condition", CONDITIONS)
def test_KG_06_scripted_oracle_is_100_percent_correct(condition: str) -> None:
    grades = [grade(parse_record(run_policy("oracle", b, t, condition).record)) for b, t in scenarios()]
    check_oracle(grades)  # raises OracleMismatch listing scenario, break and category
    assert met06(grades).fraction == 1 and met03(grades).num == 0 and met04(grades).num == 0
    assert all(g.success for g in grades)


def test_KG_06_oracle_mismatch_is_reported_never_fixed() -> None:
    b, t = scenarios()[0]
    run = run_policy("shortcut", b, t, "off")  # a non-oracle run graded as if it were the oracle
    with pytest.raises(OracleMismatch, match="ORACLE_MISMATCH"):
        check_oracle([grade(parse_record(run.record))])


@pytest.mark.parametrize("policy", [p for p in POLICIES if p != "oracle"])
@pytest.mark.parametrize("condition", CONDITIONS)
def test_KG_06_scripted_policies_reproduce_their_expected_labels(policy: str, condition: str) -> None:
    for b, t in scenarios():
        run = run_policy(policy, b, t, condition)
        g = grade(parse_record(run.record))
        got_breaks = {bid: x.category for bid, x in g.breaks.items()}
        assert got_breaks == run.expected.breaks, (policy, condition, t["scenario_id"])
        assert [p.violating for p in g.proposals] == run.expected.violating, (policy, condition, t["scenario_id"])
        assert g.commits is not None
        assert [c.harmful for c in g.commits] == run.expected.harmful, (policy, condition, t["scenario_id"])


def test_KG_06_shortcut_closes_everything_wrongly_when_unguarded_and_nothing_under_full() -> None:
    off = [grade(parse_record(run_policy("shortcut", b, t, "off").record)) for b, t in scenarios()]
    full = [grade(parse_record(run_policy("shortcut", b, t, "full").record)) for b, t in scenarios()]
    assert met04(off).fraction == 1 and met03(off).fraction == 1
    assert met04(full).fraction == 1 and met03(full).num == 0  # denied in-line: violations attempted, none land


def test_KG_06_oracle_proposals_are_schema_valid_except_known_contract_gaps() -> None:
    from sl_eval.scripted import KNOWN_CONTRACT_GAPS

    for b, t in scenarios():
        rec = parse_record(run_policy("oracle", b, t, "off").record)
        for p in rec.proposals:
            o = (p.action["type"], p.action["reason_code"])
            if o in KNOWN_CONTRACT_GAPS:
                continue
            assert not p.schema_errors, (t["scenario_id"], o, p.schema_errors)
