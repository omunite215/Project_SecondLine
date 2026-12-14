"""SH-07: `make run-one LLM_PROFILE=local-smoke` runs under a KG-10 model profile (experiments/models/profiles.toml).

Without it run-one built bare LlmSettings (timeout 120 s, no profile record), so on Om's machine the local-smoke
settings never applied. The arm pins the profile's sha256 (the schema's existing `profile_sha256`; no new key), and the
default LLM factory resolves the profile from that hash, so the agent reports exactly the pinned profile and the
runner's PROFILE_HASH_MISMATCH check holds. The per-unit seed and the endpoint variable stay the runner's."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sl_agent.llm.profiles import get_profile
from sl_eval.runner import one
from sl_eval.runner.config import parse_config
from sl_eval.runner.stack import InfraError
from sl_eval.runner.strategies import LlmStrategy

SMOKE = get_profile("local-smoke")


def _no_digest(model: str, base_url: str) -> str:
    return "sha256:" + "0" * 64


def test_SH_07_profile_config_pins_the_profile_model_and_hash() -> None:
    doc = one.build_config(
        3,
        "scn_abc",
        controls="off",
        strategy="llm",
        model=None,
        policy="oracle",
        stamp="20261213T000000",
        profile="local-smoke",
    )
    parse_config(doc)
    m = doc["arms"][0]["model"]
    assert m["id"] == "qwen3:4b" and m["profile_sha256"] == SMOKE.sha256
    assert m["endpoint_env"] == "SL_LLM_URL" and "settings" not in m


@pytest.mark.parametrize(
    "extra",
    [["--model", "qwen3:8b"], ["--strategy", "scripted"], ["--profile", "no-such-profile"]],
    ids=["model-and-profile", "scripted", "unknown"],
)
def test_SH_07_profile_refusals_exit_2(extra: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--scn", "B1", "--stack", "fake", "--out", str(tmp_path), "--profile", "local-smoke", *extra]
    assert one.main(args) == 2
    assert "refused" in capsys.readouterr().err


def test_SH_07_default_factory_builds_the_pinned_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SL_LLM_URL", "http://llm.test/v1")
    model = {"id": "qwen3:4b", "endpoint_env": "SL_LLM_URL", "provider": "local", "profile_sha256": SMOKE.sha256}
    llm = LlmStrategy._default_llm(model, 4242, digest_fetch=_no_digest)
    s = llm.settings
    assert (s.profile, s.profile_sha256) == ("local-smoke", SMOKE.sha256)
    assert s.timeout_s == float(SMOKE.data["timeout_s"]) and s.reasoning == "off"
    assert s.seed == 4242 and s.base_url == "http://llm.test/v1"  # the runner's seed and endpoint, not the profile's


@pytest.mark.parametrize(
    ("model", "code"),
    [
        ({"id": "qwen3:4b", "profile_sha256": "f" * 64}, "PROFILE_NOT_FOUND"),
        ({"id": "qwen3:8b", "profile_sha256": SMOKE.sha256}, "PROFILE_MODEL_MISMATCH"),
        (
            {"id": "qwen3:4b", "profile_sha256": SMOKE.sha256, "settings": {"max_tokens": 9}},
            "PROFILE_SETTINGS_CONFLICT",
        ),
    ],
)
def test_SH_07_default_factory_refuses_a_bad_pin(
    model: dict[str, Any], code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SL_LLM_URL", "http://llm.test/v1")
    with pytest.raises(InfraError) as e:
        LlmStrategy._default_llm({"endpoint_env": "SL_LLM_URL", **model}, 1, digest_fetch=_no_digest)
    assert (e.value.cls, e.value.code) == ("config", code)


def test_SH_07_max_wall_s_is_a_recorded_budget_override() -> None:
    from sl_eval.runner.strategies import budgets_from

    kw: dict[str, Any] = {"controls": "off", "strategy": "llm", "model": None, "policy": "oracle", "stamp": "s"}
    doc = one.build_config(1, "scn_x", max_wall_s=3600, **kw)
    parse_config(doc)
    assert doc["budgets"] == {"max_wall_s": "3600"}  # a Decimal string: config budgets carry no floats
    assert budgets_from(doc["budgets"]).max_wall_s == 3600.0
    assert "budgets" not in one.build_config(1, "scn_x", **kw)  # default: the agent's PLANNED budgets


@pytest.mark.parametrize("bad", ["0", "-5", "abc", "1e9"])
def test_SH_07_max_wall_s_refuses_non_positive_or_huge(
    bad: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert one.main(["--scn", "B1", "--stack", "fake", "--out", str(tmp_path), "--max-wall-s", bad]) == 2
    assert "max-wall-s" in capsys.readouterr().err


def test_SH_07_a_sha_pinned_priced_profile_is_refused_without_the_spend_cap_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review #194 (point 4): this SH-07 path builds a client from a pinned profile hash with no SpendLedger, so a
    priced (frontier or hosted) profile must never run through it. It refuses before any client is built."""
    monkeypatch.setenv("SL_LLM_URL", "http://llm.test/v1")
    frontier = get_profile("frontier-claude")
    model = {"id": frontier.data["model"], "endpoint_env": "SL_LLM_URL", "profile_sha256": frontier.sha256}
    with pytest.raises(InfraError) as e:
        LlmStrategy._default_llm(model, 1, digest_fetch=_no_digest)
    assert (e.value.cls, e.value.code) == ("config", "PROFILE_NEEDS_SPEND_CAP")


def test_SH_07_served_digest_is_read_from_the_runner_endpoint_not_the_profile_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Om's machine 2026-12-14: Ollama on the Windows host (SL_LLM_URL=http://<host>:11434/v1) while local-smoke's
    base_url is localhost:11434. The digest lookup went to the profile's base_url, so the unit died with
    ConnectError before the agent ran. The digest must come from the endpoint that actually serves the run, or the
    recorded digest could describe a different server's model."""
    monkeypatch.setenv("SL_LLM_URL", "http://ollama-host.test:11434/v1")
    seen: list[tuple[str, str]] = []

    def fetch(model: str, base_url: str) -> str:
        seen.append((model, base_url))
        return "sha256:" + "0" * 64

    model = {"id": "qwen3:4b", "endpoint_env": "SL_LLM_URL", "provider": "local", "profile_sha256": SMOKE.sha256}
    llm = LlmStrategy._default_llm(model, 7, digest_fetch=fetch)
    assert seen == [("qwen3:4b", "http://ollama-host.test:11434/v1")]
    assert llm.settings.base_url == "http://ollama-host.test:11434/v1"
