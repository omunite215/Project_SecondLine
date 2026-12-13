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
