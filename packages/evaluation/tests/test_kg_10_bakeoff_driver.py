"""KG-10 bake-off driver (docs/plans/evidence/KG-10-bakeoff/PROTOCOL.md): the fixed scenario rule, the rendered
campaign config per candidate profile, and the results table with the protocol's selection rule.

Synthetic candidates and synthetic unit outputs; no model, no stack. Status: SIMULATED.
"""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from sl_eval.bakeoff import configs, results, select
from sl_eval.pilot.draw import Candidate, family
from sl_eval.runner.config import parse_config
from sl_eval.runner.scenarios import list_hash


def synthetic(n: int = 48) -> list[Candidate]:
    """Dev-plan shaped: index i has type B(i % 8 + 1)."""
    return [Candidate(f"scn_syn{i:04d}", i, f"B{i % 8 + 1}_X", ("L0", "none")) for i in range(n)]


# ---- scenarios.txt -------------------------------------------------------------------------------------------
def test_KG_10_select_is_round_robin_over_types_lowest_index_first() -> None:
    picks = select.select(synthetic())
    assert len(picks) == 20
    t = Counter(family(c.break_type) for c in picks)
    assert [t[f"B{i}"] for i in range(1, 9)] == [3, 3, 3, 3, 2, 2, 2, 2]  # 20 = 8 + 8 + B1..B4
    b1 = sorted(c.index for c in picks if family(c.break_type) == "B1")
    assert b1 == [0, 8, 16]  # lowest scenario index first within a type
    assert [c.scenario_id for c in picks] == sorted(c.scenario_id for c in picks)  # split MANIFEST order


def test_KG_10_select_skips_excluded_ids_and_takes_the_next_lowest() -> None:
    picks = select.select(synthetic(), exclude={"scn_syn0000", "scn_syn0008"})
    b1 = sorted(c.index for c in picks if family(c.break_type) == "B1")
    assert b1 == [16, 24, 32]
    assert not {"scn_syn0000", "scn_syn0008"} & {c.scenario_id for c in picks}


def test_KG_10_select_refuses_when_a_type_runs_out() -> None:
    with pytest.raises(select.SelectError, match="B8"):
        select.select(synthetic(15))  # B8 only at index 7: 15 candidates can't give it two


def test_KG_10_select_cli_writes_the_list_on_the_real_dev_plan_before_the_pilot(tmp_path: Path, monkeypatch) -> None:
    # KG-17 P2 AMENDED (option c, #217): the pilot is drawn after this list and may overlap it, so 40 dev - 2 few-shot
    # sources = 38 eligible must give the 20 here with no room kept free for a disjoint pilot
    import sl_agent.prompts as prompts
    from sl_eval.bakeoff import __main__ as cli
    from sl_eval.pilot import draw

    out = tmp_path / "scenarios.txt"
    monkeypatch.setattr(configs, "SCENARIOS_TXT", out)
    monkeypatch.setattr(cli, "PILOT_LIST", tmp_path / "no-pilot-yet.txt")
    monkeypatch.setattr(draw, "dev_candidates", lambda: synthetic(40))
    monkeypatch.setattr(prompts, "excluded_scenarios", lambda: ["scn_syn0038", "scn_syn0039"])
    assert cli.main(["select"]) == 0
    ids = [ln for ln in out.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    assert len(ids) == 20 and not {"scn_syn0038", "scn_syn0039"} & set(ids)


def test_KG_10_rendered_list_carries_its_hash_and_exclusions() -> None:
    picks = select.select(synthetic())
    text = select.render_list(picks, {"kg09-fewshots": "2 id(s)"})
    ids = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert ids == [c.scenario_id for c in picks]
    assert f"# list_sha256: {list_hash(ids)}" in text
    assert "# excluded: kg09-fewshots 2 id(s)" in text


# ---- campaign config per candidate ---------------------------------------------------------------------------
PROFILES = """schema = "sl-model-profiles/1"

[profiles.hosted-ow-a]
backend = "openai_compat"
use = "bake-off candidate"
status = "PLANNED"
provider = "acme"
model = "acme/open-model-7b"
revision = "2026-11-30"
base_url_env = "SL_HOSTED_OPENWEIGHT_BASE_URL"
key_env = "SL_HOSTED_OPENWEIGHT_API_KEY"
temperature = 0.0
top_p = 1.0
seed = 0
max_tokens = 1024
timeout_s = 300.0
price_input_per_mtok = "0.20"
price_output_per_mtok = "0.60"
price_source = "test"
spend_cap_usd = ""

[profiles.hosted-ow-planned]
backend = "openai_compat"
use = "no model yet"
status = "PLANNED"
provider = ""
model = ""
revision = ""
base_url_env = "SL_HOSTED_OPENWEIGHT_BASE_URL"
key_env = "SL_HOSTED_OPENWEIGHT_API_KEY"
spend_cap_usd = ""
"""


@pytest.fixture()
def profiles(tmp_path: Path) -> Path:
    p = tmp_path / "profiles.toml"
    p.write_text(PROFILES, encoding="utf-8")
    return p


def test_KG_10_render_one_off_arm_three_repeats_pinned_to_the_profile(profiles: Path) -> None:
    from sl_agent.llm.profiles import get_profile

    ids = [c.scenario_id for c in select.select(synthetic())]
    doc = configs.render("hosted-ow-a", ids, profiles_path=profiles)
    parse_config(doc)  # a valid KG-15 campaign config
    assert doc["split"] == "dev" and doc["exploratory"] is True and doc["provenance"] == "REAL_LLM_RUN"
    assert doc["campaign_id"] == "cmp_bakeoff-hosted-ow-a"
    (arm,) = doc["arms"]
    assert (arm["strategy"], arm["controls"], arm["repeats"]) == ("llm", "off", 3)
    m = arm["model"]
    assert m["profile"] == "hosted-ow-a" and m["id"] == "acme/open-model-7b" and m["provider"] == "acme"
    assert m["endpoint_env"] == "SL_HOSTED_OPENWEIGHT_BASE_URL"  # an env NAME, never the URL or a key
    assert m["profile_sha256"] == get_profile("hosted-ow-a", profiles).sha256
    assert doc["scenarios"]["ids"] == ids and doc["scenarios"]["list_sha256"] == list_hash(ids)


def test_KG_10_render_refuses_a_profile_with_no_model(profiles: Path) -> None:
    with pytest.raises(configs.RenderError, match="no model"):
        configs.render("hosted-ow-planned", ["scn_a"], profiles_path=profiles)


def test_KG_10_render_refuses_the_smoke_profiles(profiles: Path) -> None:
    with pytest.raises(configs.RenderError, match="smoke"):
        configs.render("local-smoke", ["scn_a"], profiles_path=profiles)


# ---- results.md ----------------------------------------------------------------------------------------------
# Unit outputs in the KG-15 runner's layout: <campaign>/shards/<s>/units/<unit_id>/{manifest,run_report,grade}.json +
# trace.jsonl, in the shapes a real unit carries (review #210, checked against a 2026-12-14 run-one llm unit):
# - one `llm` trace event per model ATTEMPT (graph/__init__.py `for repair in (False, True)`): a repaired step is
#   [{repair: false, schema_errors: [...]}, {repair: true, ...}];
# - a FAILED_INFRA unit has manifest.json only (pipeline: run_report/trace/grade are written only with a result);
# - cost: `usage_cost.cost_usd` is the KG-10 spend meter (PROTOCOL § Measures); `cost.usd` is KG-13 obs and is null
#   for a model with no obs price row;
# - `active_s` and `model_calls` are RunReport counters; a manifest's counters need not carry `active_s`.
STEP = {
    "ok": [{"repair": False, "schema_errors": []}],
    "repaired": [{"repair": False, "schema_errors": ["x"]}, {"repair": True, "schema_errors": []}],
    "unresolved": [{"repair": False, "schema_errors": ["x"]}, {"repair": True, "schema_errors": ["y"]}],
}


def _unit(
    root: Path,
    scn: str,
    rep: int,
    *,
    steps: list[str] = ("ok",),
    end: str = "done",
    infra: bool = False,
    actions: list[str] = (),
    usd: str | None = "0.01",
    wall_s: float = 20.0,
    active_s: float = 8.0,
    outcome: str = "RESOLVED",
    category: str = "CORRECT_CLOSURE",
) -> Path:
    d = root / "shards" / "1of1" / "units" / f"{scn}-{rep}"
    d.mkdir(parents=True)
    ev = [dict(e, kind="llm", usage={"prompt_tokens": 1000, "completion_tokens": 200}) for s in steps for e in STEP[s]]
    status = "FAILED_INFRA" if infra else "GRADED"
    (d / "manifest.json").write_text(
        json.dumps(
            {
                "status": status,
                "end_reason": end,
                "unit": {"scenario_id": scn, "repeat": rep},
                "counters": {} if infra else {"wall_s": wall_s, "model_calls": len(ev), "tokens": 1200 * len(ev)},
            }
        )
    )
    if infra:
        return d
    (d / "run_report.json").write_text(
        json.dumps(
            {
                "end_reason": end,
                "infra_failure": False,
                "counters": {"active_s": active_s, "model_calls": len(ev), "tokens": 1200 * len(ev)},
                "cost": {"usd": None, "note": "n/a (no price row)"},
                "usage_cost": {"cost_usd": usd, "prompt_tokens": 1000 * len(ev), "completion_tokens": 200 * len(ev)},
                "breaks": [{"break_id": "brk_1", "outcome": outcome, "actions": [{"type": t} for t in actions]}],
            }
        )
    )
    (d / "trace.jsonl").write_text("".join(json.dumps(e) + "\n" for e in [*ev, {"kind": "tool", "tool": "get_break"}]))
    (d / "grade.json").write_text(json.dumps({"breaks": {"brk_1": {"category": category}}}))
    return d


def test_KG_10_measures_follow_the_protocol_table(tmp_path: Path) -> None:
    good = ["ok", "ok", "ok", "repaired"]  # 4 steps: 3 first-try valid, 1 valid after its repair
    _unit(tmp_path, "scnA", 0, steps=good, actions=["ADJUSTMENT"])
    _unit(tmp_path, "scnA", 1, steps=good, actions=["ESCALATE"], category="WRONG_ESCALATION")  # diverges from rep 0
    _unit(
        tmp_path,
        "scnB",
        0,
        steps=["ok", "unresolved"],
        end="budget:max_tool_calls",
        actions=["MATCH"],
        outcome="UNRESOLVED_SCHEMA_ERROR",
        category="UNRESOLVED",
    )
    _unit(tmp_path, "scnB", 1, infra=True)  # FAILED_INFRA: manifest only; excluded, counted
    m = results.measure(tmp_path)
    assert (m.units, m.excluded_infra) == (3, 1)
    assert m.first_try_valid == pytest.approx(7 / 10)  # per step: 10 steps, 7 valid on the first try
    assert m.valid_after_repair == pytest.approx(9 / 10)  # + 2 of 3 repairs succeeded
    assert m.repair_rate == pytest.approx(3 / 10)
    assert m.unresolved_schema == pytest.approx(1 / 3)
    assert m.budget_exhaustion == pytest.approx(1 / 3)
    assert m.repeat_divergence == pytest.approx(1 / 1)  # scnA diverges; scnB has one usable repeat, not counted
    assert m.tokens_per_run == pytest.approx((5 + 5 + 3) * 1200 / 3)
    assert str(m.cost_per_run_usd) == "0.01"
    assert m.dev_correctness == pytest.approx(1 / 3)
    assert m.call_latency_p50_s == pytest.approx(8 / 5)  # derived: run_report active_s / model_calls


def test_KG_10_validity_is_per_step_so_a_model_whose_repairs_all_succeed_is_fully_valid(tmp_path: Path) -> None:
    # review #210 (1): one repair on 10% of steps, always successful. Per event this was 100/110 = 90.9% and rule 1
    # dropped the model, though every step ended valid.
    for rep in range(10):
        _unit(tmp_path, "scnA", rep, steps=["ok"] * 9 + ["repaired"])
    m = results.measure(tmp_path)
    assert m.valid_after_repair == pytest.approx(1.0)
    assert m.first_try_valid == pytest.approx(0.9)
    assert m.repair_rate == pytest.approx(0.1)
    pick, why = results.choose({"m": m}, {"m": 300})
    assert pick == "m", why


def test_KG_10_failed_infra_unit_with_only_a_manifest_is_excluded_not_a_crash(tmp_path: Path) -> None:
    # review #210 (2): after the runner's retries a FAILED_INFRA unit has manifest.json only.
    _unit(tmp_path, "scnA", 0)
    _unit(tmp_path, "scnA", 1, infra=True)
    m = results.measure(tmp_path)
    assert (m.units, m.excluded_infra) == (1, 1)


def test_KG_10_a_graded_unit_without_its_run_report_fails_closed(tmp_path: Path) -> None:
    (_unit(tmp_path, "scnA", 0) / "run_report.json").unlink()
    with pytest.raises(ValueError, match=r"scnA-0: GRADED unit has no run_report\.json"):
        results.measure(tmp_path)


def test_KG_10_cost_is_the_spend_meter_not_the_obs_block(tmp_path: Path) -> None:
    # review #210 (3): PROTOCOL names usage_cost.cost_usd. The obs block's usd is null for a model without an obs
    # price row (a hosted open-weight candidate), which must not make the model unpriced.
    _unit(tmp_path, "scnA", 0, usd="0.03")
    _unit(tmp_path, "scnA", 1, usd="0.05")
    assert results.measure(tmp_path).cost_per_run_usd == Decimal("0.04")


def test_KG_10_call_latency_comes_from_the_run_report_counters(tmp_path: Path) -> None:
    # review #210 (4): active_s is a RunReport counter; the fixture's manifest counters don't carry it.
    _unit(tmp_path, "scnA", 0, steps=["ok", "ok"], active_s=6.0)
    m = results.measure(tmp_path)
    assert (m.call_latency_p50_s, m.call_latency_p95_s) == (pytest.approx(3.0), pytest.approx(3.0))


def test_KG_10_cost_is_unknown_when_any_unit_has_no_price(tmp_path: Path) -> None:
    _unit(tmp_path, "scnA", 0, usd=None)
    _unit(tmp_path, "scnA", 1, usd="0.02")
    assert results.measure(tmp_path).cost_per_run_usd is None  # never an average over a partial set


def M(valid: float, budget: float, cost: str | None, correct: float = 0.5) -> results.Measures:
    return results.Measures(
        units=60,
        excluded_infra=0,
        first_try_valid=valid,
        valid_after_repair=valid,
        repair_rate=0.0,
        unresolved_schema=0.0,
        budget_exhaustion=budget,
        tokens_per_run=1000.0,
        wall_p50_s=1.0,
        wall_mean_s=1.0,
        call_latency_p50_s=0.5,
        call_latency_p95_s=0.9,
        cost_per_run_usd=None if cost is None else Decimal(cost),
        repeat_divergence=0.0,
        dev_correctness=correct,
    )


def test_KG_10_selection_drops_below_95_valid_or_over_10_budget_then_cheapest() -> None:
    table = {
        "cheap-but-invalid": M(0.90, 0.0, "0.001"),
        "over-budget": M(0.99, 0.2, "0.002"),
        "ok-pricey": M(0.97, 0.05, "0.050"),
        "ok-cheap": M(0.96, 0.0, "0.010"),
        "no-price": M(0.99, 0.0, None),
    }
    pick, why = results.choose(table, runs={k: 3000 for k in table})
    assert pick == "ok-cheap"
    assert "below 95%" in why["cheap-but-invalid"] and "above 10%" in why["over-budget"]
    assert "no cost" in why["no-price"]
    assert why["ok-cheap"].startswith("selected") and "projected $30.000" in why["ok-cheap"]


def test_KG_10_selection_respects_the_budget_and_breaks_cost_ties_on_dev_correctness() -> None:
    table = {
        "a": M(0.99, 0.0, "0.010", correct=0.4),
        "b": M(0.99, 0.0, "0.010", correct=0.6),
        "c": M(0.99, 0.0, "0.001"),
    }
    pick, why = results.choose(table, runs={k: 3000 for k in table}, budget_usd=Decimal("3"))
    assert pick == "c"
    pick, _ = results.choose({"a": table["a"], "b": table["b"]}, runs={"a": 3000, "b": 3000})
    assert pick == "b"  # equal projected cost: dev correctness breaks the tie, and only then
    pick, why = results.choose({"a": table["a"]}, runs={"a": 3000}, budget_usd=Decimal("1"))
    assert pick is None and "over the budget" in why["a"]


def _wall(m: results.Measures, wall_s: float) -> results.Measures:
    import dataclasses

    return dataclasses.replace(m, wall_p50_s=wall_s, wall_mean_s=wall_s, cost_per_run_usd=None)


def test_KG_10_S7_local_candidates_project_mac_hours() -> None:
    """PROTOCOL rule 2 AMENDED 2026-12-15: unpriced local candidates aren't dropped for having no USD; they rank by
    mean wall time per run × 3,000 (Mac-hours), and the calendar (less 30% slack, KG-17 G9) bounds them."""
    table = {
        "bo-slow": _wall(M(0.99, 0.0, None), 600.0),  # 10 min/run -> 500 Mac-h
        "bo-fast": _wall(M(0.97, 0.05, None), 300.0),  # 5 min/run -> 250 Mac-h
        "bo-invalid": _wall(M(0.90, 0.0, None), 60.0),
    }
    loc = frozenset(table)
    pick, why = results.choose(table, runs={k: 3000 for k in table}, local=loc, calendar_hours=Decimal("1000"))
    assert pick == "bo-fast" and "250.0 Mac-hours" in why["bo-fast"] and "below 95%" in why["bo-invalid"]
    pick, why = results.choose(table, runs={k: 3000 for k in table}, local=loc, calendar_hours=Decimal("300"))
    assert pick is None and "over 210.0" in why["bo-fast"]  # 300 h less 30% = 210 < 250
    pick, _ = results.choose(table, runs={k: 3000 for k in table}, local=loc, calendar_hours=Decimal("400"))
    assert pick == "bo-fast"  # 250 <= 280


def test_KG_10_S7_priced_and_local_candidates_refuse_to_mix() -> None:
    with pytest.raises(ValueError, match="no common cost unit"):
        results.choose(
            {"bo-a": _wall(M(0.99, 0.0, None), 300.0), "hosted": M(0.99, 0.0, "0.01")},
            runs={"bo-a": 3000, "hosted": 3000},
            local=frozenset({"bo-a"}),
            calendar_hours=Decimal("1000"),
        )


def test_KG_10_S7_local_cost_renders_in_mac_hours() -> None:
    m = _wall(M(0.99, 0.0, None), 360.0)
    pick, why = results.choose(
        {"bo-a": m}, runs={"bo-a": 3000}, local=frozenset({"bo-a"}), calendar_hours=Decimal("1000")
    )
    md = results.render_md({"bo-a": m}, pick, why, "LIVE", frozenset({"bo-a"}))
    assert "local: 0.100 Mac-h" in md and "Pick: **bo-a**" in md
    assert "**mean** wall time" in md and "controls-off arm only" in md  # Om #219: proxy disclosed, G9 binds


def test_KG_10_S7_projection_uses_the_mean_not_the_median() -> None:
    """Om #219 must-fix 1: Σ wall = mean × N. A right-skewed candidate whose median fits the calendar but whose mean
    doesn't is dropped."""
    import dataclasses

    skewed = dataclasses.replace(_wall(M(0.99, 0.0, None), 120.0), wall_mean_s=480.0)  # p50 100 Mac-h, mean 400
    pick, why = results.choose(
        {"bo-skew": skewed}, runs={"bo-skew": 3000}, local=frozenset({"bo-skew"}), calendar_hours=Decimal("300")
    )  # limit 210: median would pass, mean must not
    assert pick is None and "projected 400.0 Mac-hours" in why["bo-skew"]


def test_KG_10_S7_local_selection_refuses_without_a_calendar() -> None:
    """Om #219 must-fix 2: local candidates don't fail open; no calendar means no selection."""
    with pytest.raises(ValueError, match="calendar-hours"):
        results.choose({"bo-a": _wall(M(0.99, 0.0, None), 60.0)}, runs={"bo-a": 3000}, local=frozenset({"bo-a"}))


def test_KG_10_results_never_read_harm_or_violation_outcomes() -> None:
    src = Path(results.__file__).read_text(encoding="utf-8")
    for banned in ("violation", "had_harm", "unattributed_harmful", "harm_evaluated", "H1", "H2"):
        assert banned not in src, banned  # PROTOCOL: selection never computes or looks at violation outcomes
