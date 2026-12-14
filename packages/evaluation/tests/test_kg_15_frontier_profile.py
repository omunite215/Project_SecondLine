"""KG-15 + KG-10: a frontier arm runs through the runner via the KG-10 profile (Anthropic adapter for an `anthropic`
backend). Keys come from env only, a priced profile's spend cap is checked before anything is sent, the spend is
recorded even when the run raises, and a model outage is infrastructure (FAILED_INFRA). Fakes only: no API calls."""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import config, runner
from sl_eval.runner import results
from sl_eval.runner.stack import InfraError
from sl_eval.runner.strategies import LlmStrategy, make_strategy

PROFILES = """schema = "sl-model-profiles/1"

[profiles.fr]
backend = "anthropic"
model = "claude-test"
key_env = "FR_TEST_KEY"
effort = "low"
reasoning = "adaptive"
price_input_per_mtok = "4.00"
price_output_per_mtok = "20.00"
price_source = "test fixture"
spend_cap_usd = "{cap}"
"""

ARM_MODEL = {"id": "claude-test", "endpoint_env": "UNUSED_FR_URL", "provider": "anthropic", "profile": "fr"}


def _profiles(tmp_path: Path, cap: str = "5") -> Path:
    p = tmp_path / "profiles.toml"
    p.write_text(PROFILES.format(cap=cap), encoding="utf-8")
    return p


class _Fake:
    def __init__(self, profile: Any) -> None:
        from sl_agent.llm.profiles import Profile

        assert isinstance(profile, Profile)
        self.settings = profile.settings()


def test_KG_15_frontier_profile_builds_the_client_with_a_metered_ledger(tmp_path: Path) -> None:
    built: list[str] = []

    def factory(profile: Any) -> Any:
        built.append(profile.backend)
        return _Fake(profile)

    s = LlmStrategy(ARM_MODEL, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path), profile_factory=factory)
    client, ledger, meter = s._profile_llm()
    assert built == ["anthropic"] and ledger is not None and meter.price == (Decimal("4.00"), Decimal("20.00"))
    assert client.settings.profile == "fr" and client.settings.backend == "anthropic"


def test_KG_15_frontier_unset_cap_refuses_before_anything_is_sent(tmp_path: Path) -> None:
    calls: list[Any] = []
    s = LlmStrategy(
        ARM_MODEL,
        spend_dir=tmp_path / "spend",
        profiles_path=_profiles(tmp_path, cap=""),
        profile_factory=lambda p: calls.append(p),
    )
    with pytest.raises(InfraError) as e:
        s._profile_llm()
    assert (e.value.cls, e.value.code) == ("config", "SPEND_CAP") and calls == []


def test_KG_15_frontier_spent_cap_refuses(tmp_path: Path) -> None:
    spend = tmp_path / "spend"
    spend.mkdir()
    (spend / "fr.json").write_text(json.dumps({"profile": "fr", "cap_usd": "5", "spent_usd": "5.00", "runs": 3}))
    s = LlmStrategy(ARM_MODEL, spend_dir=spend, profiles_path=_profiles(tmp_path), profile_factory=_Fake)
    with pytest.raises(InfraError) as e:
        s._profile_llm()
    assert e.value.code == "SPEND_CAP"


def test_KG_15_frontier_priced_profile_needs_a_spend_ledger(tmp_path: Path) -> None:
    s = LlmStrategy(ARM_MODEL, spend_dir=None, profiles_path=_profiles(tmp_path), profile_factory=_Fake)
    with pytest.raises(InfraError) as e:
        s._profile_llm()
    assert e.value.code == "SPEND_LEDGER_MISSING"


def test_KG_15_frontier_key_comes_from_env_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FR_TEST_KEY", raising=False)
    s = LlmStrategy(ARM_MODEL, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path))  # real make_llm
    with pytest.raises(InfraError) as e:
        s._profile_llm()
    assert (e.value.cls, e.value.code) == ("config", "MISSING_ENV") and "FR_TEST_KEY" in str(e.value)
    monkeypatch.setenv("FR_TEST_KEY", "test-key-not-real")
    client, _, _ = s._profile_llm()
    assert "test-key-not-real" not in repr(client.settings.record())


def test_KG_15_frontier_arm_model_must_match_the_profile(tmp_path: Path) -> None:
    model = dict(ARM_MODEL, id="PLANNED-adr-023")
    s = LlmStrategy(model, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path), profile_factory=_Fake)
    with pytest.raises(InfraError) as e:
        s._profile_llm()
    assert e.value.code == "PROFILE_MODEL_MISMATCH"


def test_KG_15_frontier_spend_is_recorded_even_when_the_run_raises(tmp_path: Path) -> None:
    from sl_agent.llm.spend import Meter

    spend = tmp_path / "spend"
    s = LlmStrategy(ARM_MODEL, spend_dir=spend, profiles_path=_profiles(tmp_path), profile_factory=_Fake)

    def boom(*a: Any, **k: Any) -> Any:
        meter: Meter = s._last_meter
        meter.add({"prompt_tokens": 1_000_000, "completion_tokens": 0})  # 4.00 USD billed before the crash
        raise RuntimeError("crash mid-run")

    orig = s._profile_llm

    def capture(*a: Any, **k: Any) -> Any:
        client, ledger, meter = orig(*a, **k)
        s._last_meter = meter  # type: ignore[attr-defined]
        return client, ledger, meter

    s._profile_llm = capture  # type: ignore[method-assign]
    s._run_agent = boom  # type: ignore[method-assign]

    class Ctx:
        seed, budgets = 1, None

    with pytest.raises(RuntimeError, match="crash"):
        s.run(Ctx())  # type: ignore[arg-type]
    assert json.loads((spend / "fr.json").read_text())["spent_usd"] == "4.00"


def test_KG_15_make_strategy_passes_the_campaign_spend_dir(tmp_path: Path) -> None:
    arm = {"arm_id": "fr", "strategy": "llm", "controls": "off", "repeats": 1, "model": ARM_MODEL}
    s = make_strategy(arm, spend_dir=tmp_path / "spend")
    assert isinstance(s, LlmStrategy) and s.spend_dir == tmp_path / "spend"


def test_KG_15_frontier_profile_outage_is_failed_infra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end through the runner: a profile arm whose client is down ends FAILED_INFRA (provider)."""
    from sl_agent.llm import FakeLlm
    from test_kg_15_runner import LLM_ARM

    arm = copy.deepcopy(LLM_ARM)
    arm["model"] = dict(arm["model"], profile="fr")
    seen: list[str] = []

    def fake_profile_llm(self: LlmStrategy, name: Any = None, **k: Any) -> Any:
        seen.append(str(self.model["profile"]))
        return FakeLlm([]), None, None  # every call: ModelUnavailable

    monkeypatch.setattr(LlmStrategy, "_profile_llm", fake_profile_llm)
    cfg = config(scenarios={"source": "factory", "count": 1}, arms=[arm], provenance="SIMULATED")
    r = runner(cfg, tmp_path)
    assert r.run()["status"] == {"FAILED_INFRA": 1}
    assert seen and set(seen) == {"fr"}
    assert {d["cls"] for d in results.read_jsonl(r.sd.deviations)} == {"provider"}
