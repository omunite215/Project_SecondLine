"""KG-08 step 11 support: `python -m sl_agent run-dev` runs one dev bundle on the SIMULATED tool world and writes
run_report.json + trace.jsonl. It refuses anything that isn't an agent-visible dev bundle."""

from __future__ import annotations

import json

import pytest
from agent_testlib import FIXTURES
from sl_agent.__main__ import main
from sl_agent.llm import FakeLlm
from test_kg_08_graph import DONE, SUFFICIENT, adjustment


def test_KG_08_run_dev_writes_report_and_trace(tmp_path):
    bundle = json.loads((FIXTURES / "bundle_cash.json").read_text())
    rc = main(
        ["run-dev", "--bundle", str(FIXTURES / "bundle_cash.json"), "--out", str(tmp_path), "--model", "fake"],
        llm_factory=lambda settings: FakeLlm([DONE, SUFFICIENT, adjustment(bundle)], settings=settings),
    )
    assert rc == 0
    report = json.loads((tmp_path / "run_report.json").read_text())
    assert report["tools"].startswith("SIMULATED") and report["breaks"][0]["outcome"] == "RESOLVED"
    assert (tmp_path / "trace.jsonl").read_text().strip()


@pytest.mark.parametrize(
    "path", ["data/generated/eval/bundles/x.json", "data/generated/blind/x.json", "x/truth/y.json"]
)
def test_KG_08_run_dev_refuses_sealed_or_truth_paths(path, tmp_path):
    with pytest.raises(SystemExit, match="dev"):
        main(["run-dev", "--bundle", path, "--out", str(tmp_path)])
