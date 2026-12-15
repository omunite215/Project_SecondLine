"""KG-15 supervisor preflight (#208 review item 3, §12 REQ-008, OM-30): a campaign with a monitor/full arm is refused
before any unit when a one-write monitor probe run shows the supervisor watch isn't seeing events. Fake stack only;
the probe uses the contract's minimal world, never a campaign scenario."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE, config, runner
from sl_eval.runner import preflight, results
from sl_eval.runner.pipeline import CampaignAbort
from sl_eval.runner.stack import FakeStack, RunHandle

GAP = {"supervisor_gap": True, "supervisor_refusals": 0}
OFF_ONLY = [a for a in BASE["arms"] if a["controls"] == "off"]


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preflight, "WAIT_S", 0.0)


class _Spy(FakeStack):
    """Records every registered run and loaded bundle, so a test can tell the probe from the campaign's units."""

    def __init__(self, name: str = "fake", **kw: Any) -> None:
        super().__init__(**kw)
        self.name = name
        self.registered: list[tuple[str, str, str]] = []
        self.loaded: list[dict[str, Any]] = []

    def load(self, ns: str, bundle: dict[str, Any], bundle_sha256: str) -> dict[str, Any]:
        self.loaded.append(bundle)
        return super().load(ns, bundle, bundle_sha256)

    def register_run(self, ns: str, controls: str, agent_id: str, scenario_id: str, manifest_ref: str) -> RunHandle:
        self.registered.append((controls, agent_id, scenario_id))
        return super().register_run(ns, controls, agent_id, scenario_id, manifest_ref)

    def probes(self) -> list[tuple[str, str, str]]:
        return [r for r in self.registered if r[1] == preflight.AGENT_ID]


def test_KG_15_S12_REQ_008_watch_off_refuses_a_monitor_full_campaign_before_any_unit(tmp_path: Path) -> None:
    s = _Spy(end_check=GAP)
    r = runner(config(), tmp_path, s, supervisor_preflight=True)
    with pytest.raises(CampaignAbort, match=r"SUPERVISOR_NOT_WATCHING: supervisor_gap=True"):
        r.run()
    assert s.registered == s.probes() == [("monitor", preflight.AGENT_ID, preflight.SCENARIO_ID)] * preflight.TRIES
    assert not r.sd.results.exists() or results.read_jsonl(r.sd.results) == []  # no unit ran or was written
    assert len(s.retired) == preflight.TRIES  # every probe namespace retired


def test_KG_15_S12_REQ_008_live_watch_passes_and_the_campaign_runs(tmp_path: Path) -> None:
    s = _Spy()
    r = runner(config(), tmp_path, s, supervisor_preflight=True)
    out = r.run()
    assert sum(out["status"].values()) == len(r.planned())
    assert s.probes() == [("monitor", preflight.AGENT_ID, preflight.SCENARIO_ID)]
    assert s.registered[0] == s.probes()[0]  # the probe runs before the first unit


def test_KG_15_S12_REQ_008_probe_loads_only_the_contract_minimal_world(tmp_path: Path) -> None:
    s = _Spy()
    runner(config(), tmp_path, s, supervisor_preflight=True).preflight()
    world, _sha = preflight.minimal_world()
    assert s.loaded == [world]
    text = repr(world)
    for leak in ("truth_ref", "SLCANARY-", "break_type"):
        assert leak not in text


def test_KG_15_S12_REQ_008_off_only_campaign_skips_the_probe(tmp_path: Path) -> None:
    s = _Spy(end_check=GAP)
    runner(config(arms=OFF_ONLY), tmp_path, s, supervisor_preflight=True).preflight()
    assert s.probes() == []


def test_KG_15_S12_REQ_008_automatic_mode_probes_the_http_stack_only(tmp_path: Path) -> None:
    fake = _Spy(end_check=GAP)
    runner(config(), tmp_path / "a", fake).preflight()  # fake stack: end-check is scripted per test, no probe
    assert fake.probes() == []
    http = _Spy(name="http", end_check=GAP)
    with pytest.raises(CampaignAbort, match="SUPERVISOR_NOT_WATCHING"):
        runner(config(), tmp_path / "b", http).preflight()
    assert http.probes()


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"end_check": None}, "no :end-check route"),
        ({"hold_writes": True}, "probe write not executed: 202 REVIEW_REQUIRED"),
        ({"fail": {"create_ns": 99}}, "RETRYABLE_UNAVAILABLE"),
    ],
)
def test_KG_15_S12_REQ_008_unprovable_watch_is_refused_with_the_reason(
    tmp_path: Path, kw: dict[str, Any], why: str
) -> None:
    with pytest.raises(CampaignAbort, match=why):
        runner(config(), tmp_path, _Spy(**kw), supervisor_preflight=True).preflight()


def test_KG_15_S12_REQ_008_a_transient_failure_is_retried_on_a_fresh_namespace(tmp_path: Path) -> None:
    s = _Spy(fail={"end_check": 1})
    runner(config(), tmp_path, s, supervisor_preflight=True).preflight()
    assert len(s.probes()) == 2 and len(s.retired) == 2
