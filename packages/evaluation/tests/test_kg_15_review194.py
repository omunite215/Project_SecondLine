"""KG-15 review #194 (Om): the profile-hash pin is checked before any money is spent, the unit seed reaches an
openai_compat profile client, every arm that resolves to a priced profile (by name or by sha) runs through the
spend-capped ledger path, a ledger write failure never masks the unit outcome, and `settings` next to `profile` is
refused (an `endpoint_env` ≠ the profile's `base_url_env` check follows #191). Fakes only: no API calls."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from runner_testlib import BASE
from sl_eval.runner.config import ConfigError, parse_config
from sl_eval.runner.stack import InfraError
from sl_eval.runner.strategies import LlmStrategy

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

[profiles.ow]
backend = "openai_compat"
model = "org/model-8b"
base_url = "http://127.0.0.1:9/v1"
seed = 0
price_input_per_mtok = "0.10"
price_output_per_mtok = "0.20"
price_source = "test fixture"
spend_cap_usd = "5"
"""

FR = {"id": "claude-test", "endpoint_env": "UNUSED_FR_URL", "provider": "anthropic", "profile": "fr"}
OW = {"id": "org/model-8b", "endpoint_env": "OW_TEST_URL", "profile": "ow"}


def _profiles(tmp_path: Path, cap: str = "5") -> Path:
    p = tmp_path / "profiles.toml"
    p.write_text(PROFILES.format(cap=cap), encoding="utf-8")
    return p


def _sha(path: Path, name: str) -> str:
    from sl_agent.llm.profiles import get_profile

    return get_profile(name, path).sha256


def test_KG_15_S7_REQ_011_profile_hash_pin_is_checked_before_the_cap_and_the_client(tmp_path: Path) -> None:
    built: list[Any] = []
    model = dict(FR, profile_sha256="0" * 64)
    s = LlmStrategy(
        model, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path, cap=""), profile_factory=built.append
    )
    with pytest.raises(InfraError) as e:  # cap unset: a later check would say SPEND_CAP; the pin must win
        s._profile_llm(seed=7)
    assert (e.value.cls, e.value.code) == ("config", "PROFILE_HASH_MISMATCH") and built == []


def test_KG_15_S7_REQ_011_unit_seed_reaches_an_openai_compat_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = LlmStrategy(OW, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path))  # real builder
    client, ledger, _ = s._profile_llm(seed=4242)
    assert ledger is not None
    assert client.inner.settings.seed == 4242 and client.inner.settings.profile == "ow"
    assert client.inner.settings.profile_sha256 == _sha(_profiles(tmp_path), "ow")  # seeding never changes the pin


def test_KG_15_S7_REQ_011_sha_only_frontier_arm_with_no_cap_refuses(tmp_path: Path) -> None:
    """Review #194 (4): an arm pinning a priced profile only by sha256 goes through the ledger path, not #190's."""
    path = _profiles(tmp_path, cap="")
    model = {"id": "claude-test", "endpoint_env": "UNUSED_FR_URL", "profile_sha256": _sha(path, "fr")}
    built: list[Any] = []
    s = LlmStrategy(model, spend_dir=tmp_path / "spend", profiles_path=path, profile_factory=built.append)

    class Ctx:
        seed, budgets = 1, None

    with pytest.raises(InfraError) as e:
        s.run(Ctx())  # type: ignore[arg-type]
    assert (e.value.cls, e.value.code) == ("config", "SPEND_CAP") and built == []


def test_KG_15_S7_REQ_011_a_ledger_write_error_never_masks_the_unit_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sl_agent.llm.spend import SpendLedger

    class _F:
        def __init__(self, profile: Any) -> None:
            self.settings = profile.settings()

    s = LlmStrategy(FR, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path), profile_factory=_F)

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("the unit's own failure")

    def bad_add(self: SpendLedger, cost: Any) -> Any:
        raise OSError("disk full")

    s._run_agent = boom  # type: ignore[method-assign]
    monkeypatch.setattr(SpendLedger, "add", bad_add)

    class Ctx:
        seed, budgets = 1, None

    with pytest.raises(RuntimeError, match="the unit's own failure"):
        s.run(Ctx())  # type: ignore[arg-type]


def test_KG_15_S7_REQ_011_settings_next_to_profile_is_refused() -> None:
    doc = copy.deepcopy(BASE)
    arm = {
        "arm_id": "fr-off",
        "strategy": "llm",
        "controls": "off",
        "repeats": 1,
        "model": dict(FR, settings={"temperature": "0"}),
    }
    doc["arms"] = [arm]
    with pytest.raises(ConfigError, match="settings"):
        parse_config(doc)


HOSTED = """schema = "sl-model-profiles/1"

[profiles.ow]
backend = "openai_compat"
model = "org/model-8b"
revision = "2026-11-20"
provider = "testhost"
base_url_env = "OW_TEST_URL"
key_env = "OW_TEST_KEY"
price_input_per_mtok = "0.10"
price_output_per_mtok = "0.20"
price_source = "test fixture"
spend_cap_usd = "5"
"""


def test_KG_15_S7_REQ_011_endpoint_env_must_match_the_profile_base_url_env(tmp_path: Path) -> None:
    """Review #194 nit: the profile's base_url_env decides the endpoint; a different arm endpoint_env would be
    ignored at run time yet sit in the config hash, so it is refused before the cap or the client."""
    path = tmp_path / "profiles.toml"
    path.write_text(HOSTED, encoding="utf-8")
    built: list[Any] = []
    model = {"id": "org/model-8b", "endpoint_env": "OTHER_URL", "profile": "ow"}
    s = LlmStrategy(model, spend_dir=tmp_path / "spend", profiles_path=path, profile_factory=built.append)
    with pytest.raises(InfraError) as e:
        s._profile_llm(seed=1)
    assert (e.value.cls, e.value.code) == ("config", "PROFILE_ENDPOINT_CONFLICT") and built == []

    class _F:
        def __init__(self, profile: Any) -> None:
            self.settings = profile.settings()

    ok = LlmStrategy(
        dict(model, endpoint_env="OW_TEST_URL"), spend_dir=tmp_path / "spend", profiles_path=path, profile_factory=_F
    )
    client, _, _ = ok._profile_llm(seed=1)
    assert client.inner.settings.profile == "ow"


def test_KG_15_S7_REQ_011_a_failed_ledger_write_poisons_the_ledger_for_new_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Om's #194 approval follow-up: when the unit raised AND the ledger write failed, the ledger is short, so the
    process refuses every new priced run on that ledger, the same as after a clean unit (SPEND_LEDGER_WRITE)."""
    from sl_agent.llm import spend

    class _F:
        def __init__(self, profile: Any) -> None:
            self.settings = profile.settings()

    s = LlmStrategy(FR, spend_dir=tmp_path / "spend", profiles_path=_profiles(tmp_path), profile_factory=_F)

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("the unit's own failure")

    def disk_full(target: Path, text: str) -> None:
        raise OSError("disk full")

    s._run_agent = boom  # type: ignore[method-assign]
    monkeypatch.setattr(spend, "_atomic_write", disk_full)

    class Ctx:
        seed, budgets = 1, None

    with pytest.raises(RuntimeError, match="the unit's own failure"):  # the unit's error still wins
        s.run(Ctx())  # type: ignore[arg-type]
    monkeypatch.undo()  # the disk is fine again; the ledger is still short, so new runs stay refused
    with pytest.raises(InfraError) as e:
        s._profile_llm(seed=2)
    assert (e.value.cls, e.value.code) == ("config", "SPEND_CAP") and "write failed" in str(e.value)
