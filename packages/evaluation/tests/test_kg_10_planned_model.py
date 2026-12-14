"""KG-10 / ADR-023 (review #191 must-fix 1): an llm arm whose model id is still a PLANNED placeholder is refused at
preflight, before any unit runs, so a template can never send `PLANNED-adr-023` to a hosted API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from runner_testlib import config, runner
from sl_eval.runner.pipeline import CampaignAbort


def _arm(model_id: str) -> dict[str, Any]:
    return {
        "arm_id": "ow-off",
        "strategy": "llm",
        "controls": "off",
        "repeats": 1,
        "model": {"id": model_id, "endpoint_env": "SL_TEST_PLANNED_URL"},
    }


@pytest.mark.parametrize("model_id", ["PLANNED-adr-023", "PLANNED", "planned-adr-023", " PLANNED-adr-023", "\tPLANNED"])
def test_KG_10_S10_REQ_004_preflight_refuses_a_planned_model_id(
    model_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SL_TEST_PLANNED_URL", "http://hosted.test/v1")  # endpoint set: the placeholder alone refuses
    r = runner(config(scenarios={"source": "factory", "count": 1}, arms=[_arm(model_id)]), tmp_path)
    with pytest.raises(CampaignAbort, match="PLANNED_MODEL"):
        r.preflight()


def test_KG_10_S10_REQ_004_preflight_accepts_a_concrete_model_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SL_TEST_PLANNED_URL", "http://hosted.test/v1")
    r = runner(config(scenarios={"source": "factory", "count": 1}, arms=[_arm("org/model@2026-11-20")]), tmp_path)
    r.preflight()
