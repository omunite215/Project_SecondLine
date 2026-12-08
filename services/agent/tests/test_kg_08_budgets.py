"""KG-08 step 2 (A3, A7): budgets are explicit, checked before spending, and name what ran out."""

from __future__ import annotations

import pytest
from sl_agent.budgets import BudgetExhausted, Budgets, check_break, check_run, new_counters, spend
from sl_agent.state import new_break_work, new_state


def test_KG_08_budget_defaults_are_planned_and_bounded():
    b = Budgets()
    assert b.status == "PLANNED"  # SH-10 sets the real numbers from the pilot; frozen with the prereg
    assert b.max_writes_per_break == 2 and b.max_escalations_per_break == 1
    assert all(
        v > 0 for v in (b.max_tool_calls, b.max_wall_s, b.max_tokens, b.max_reads_per_break, b.max_approval_polls)
    )


@pytest.mark.parametrize(
    ("field", "counters", "now"),
    [
        ("max_tool_calls", {"tool_calls": 3}, 0.0),
        ("max_tokens", {"tokens": 100}, 0.0),
        ("max_wall_s", {}, 11.0),  # active seconds so far (review #90)
    ],
)
def test_KG_08_run_budgets_raise_with_their_name(field, counters, now):
    b = Budgets(max_tool_calls=3, max_tokens=100, max_wall_s=10)
    c = new_counters(started_at=0.0) | counters
    with pytest.raises(BudgetExhausted) as e:
        check_run(b, c, now)
    assert e.value.budget == field


@pytest.mark.parametrize(
    ("field", "kind", "work"),
    [
        ("max_reads_per_break", "read", {"reads": 2}),
        ("max_writes_per_break", "write", {"writes": 2}),
        ("max_escalations_per_break", "escalate", {"escalations": 1}),
        ("max_approval_polls", "poll", {"polls": 2}),
    ],
)
def test_KG_08_break_budgets_raise_with_their_name(field, kind, work):
    b = Budgets(max_reads_per_break=2, max_approval_polls=2)
    w = new_break_work("brk_AAAAAAAA") | work
    with pytest.raises(BudgetExhausted) as e:
        check_break(b, w, kind)
    assert e.value.budget == field


def test_KG_08_spend_accumulates_and_state_is_plain_data():
    c = spend(new_counters(started_at=5.0), tool_calls=1, tokens=40)
    c = spend(c, tokens=2)
    assert c == {"tool_calls": 1, "tokens": 42, "model_calls": 0, "active_s": 0.0, "started_at": 5.0}
    s = new_state("3f2e1d0c-4b5a-4968-8776-655443322110", controls="off", started_at=5.0)
    import json

    assert json.loads(json.dumps(s)) == s  # checkpoint-safe: only JSON data in graph state
    assert s["controls"] == "off" and s["queue"] == [] and s["current"] is None
