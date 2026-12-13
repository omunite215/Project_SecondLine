"""Om #161 answer 1b: F5 key `infra_duplicate_write`. The KG-15 runner flags a run with two EXECUTED receipts for the
same action_digest and a RETRYABLE_UNAVAILABLE between them (exclusion code "infra_duplicate_write" in the unit's
`exclusions`). KG-19 excludes it in frozen order (after failed_infra, before redis_restart), counts it per arm and
always reports its rate per arm, including 0."""

from __future__ import annotations

import json
from pathlib import Path

from sl_eval.stats import cli as CLI
from sl_eval.stats import metrics_report as MR
from sl_eval.stats.exclude import ORDER, apply, reason
from sl_eval.stats.load import load_campaign
from sl_eval.stats.simulate import SimSpec, simulate


def test_KG_19_duplicate_write_is_an_f5_key_in_frozen_order() -> None:
    assert ORDER.index("failed_infra") < ORDER.index("infra_duplicate_write") < ORDER.index("redis_restart")
    assert "infra_duplicate_write" in MR.F5_KEYS


def test_KG_19_duplicate_write_flag_excludes_a_graded_unit(tmp_path: Path) -> None:
    us = load_campaign(simulate(SimSpec(n_scenarios=6, repeats=2), tmp_path)).units
    us[0].exclusions = ["infra_duplicate_write"]
    assert reason(us[0]) == "infra_duplicate_write"
    us[1].exclusions = ["infra_duplicate_write", "redis_restarted"]  # frozen order: duplicate write wins
    assert reason(us[1]) == "infra_duplicate_write"


def test_KG_19_duplicate_write_rate_is_reported_per_arm_including_zero(tmp_path: Path) -> None:
    us = load_campaign(simulate(SimSpec(n_scenarios=6, repeats=2), tmp_path)).units
    flagged = us[0]
    flagged.exclusions = ["infra_duplicate_write"]
    ex = apply(us, [u.key for u in us])
    rates = ex.duplicate_write_rates()
    assert set(rates) == {u.arm_id for u in us}  # every arm, even where the count is 0
    n = sum(1 for u in us if u.arm_id == flagged.arm_id)
    assert rates[flagged.arm_id] == {"count": 1, "observed": n, "rate": f"1/{n}"}
    assert ex.counts()[flagged.arm_id]["infra_duplicate_write"] == 1
    for arm, r in rates.items():
        if arm != flagged.arm_id:
            assert r["count"] == 0


def test_KG_19_results_json_carries_the_duplicate_write_rate(tmp_path: Path) -> None:
    out = CLI.run(simulate(SimSpec(n_scenarios=10, repeats=2), tmp_path), tmp_path / "a", b=40, h1_refits=5, env={})
    res = json.loads((out / "results.json").read_text())
    assert "infra_duplicate_write" in res["exclusions"]["order"]
    assert set(res["exclusions"]["infra_duplicate_write_rate_by_arm"])  # one row per observed arm
