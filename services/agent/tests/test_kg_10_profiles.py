"""KG-10 S1/S3/S7: profiles are the one switch; they hold no secrets, money is Decimal, a PLANNED profile refuses
to run, the profile hash is recorded, and Ollama digests are pinned or recorded."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from sl_agent.llm.anthropic_native import AnthropicLlm, MissingApiKey
from sl_agent.llm.factory import make_llm, resolved_settings
from sl_agent.llm.ollama import DigestMismatch, api_root, check_digest, served_digest
from sl_agent.llm.openai_compat import OpenAICompatLlm
from sl_agent.llm.profiles import DEFAULT_PATH, ProfileError, get_profile, load_profiles, mutable_alias

HEAD = 'schema = "sl-model-profiles/1"\n'
LOCAL = """
[profiles.p]
backend = "openai_compat"
model = "m"
base_url = "http://localhost:11434/v1"
"""


def write(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "profiles.toml"
    p.write_text(HEAD + body, encoding="utf-8")
    return p


def test_KG_10_committed_profiles_load_and_hash_is_stable():
    a, b = load_profiles(), load_profiles(DEFAULT_PATH)
    assert set(a) == {
        "local-mac",
        "local-smoke",
        "bo-qwen3-8b",
        "bo-gemma3-4b",
        "bo-llama32-3b",
        "explorer-vllm",
        "frontier-claude",
        "hosted-openweight",
    }
    assert all(a[n].sha256 == b[n].sha256 and len(a[n].sha256) == 64 for n in a)
    # nothing frozen before the bake-off / ADR-023; the frontier arm was cut 2026-12-15 (PROTOCOL AMENDED)
    # ADR-023 ACCEPTED 2026-12-16: the campaign model's profile is FROZEN; the frontier arm stays CUT
    assert {n: p.status for n, p in a.items() if p.status != "PLANNED"} == {
        "frontier-claude": "CUT",
        "bo-llama32-3b": "FROZEN",
    }


def test_KG_10_bakeoff_candidates_are_three_pinned_local_families():
    """PROTOCOL AMENDED 2026-12-15: the candidates are Ollama models on Kunal's Mac, one per family, each pinned to its
    served digest, with the same sampling and budget settings (only qwen3 has a think switch)."""
    ps = load_profiles()
    bo = {n: p for n, p in ps.items() if n.startswith("bo-")}
    assert set(bo) == {"bo-qwen3-8b", "bo-gemma3-4b", "bo-llama32-3b"}
    for p in bo.values():
        d = p.data
        assert d["digest_source"] == "ollama" and len(d["digest"]) == 64 and not p.planned
        same = (d["temperature"], d["top_p"], d["seed"], d["max_tokens"], d["context_len"])
        assert same == (0.0, 1.0, 0, 1024, 16384)
        assert p.price() is None  # unpriced: rule 2 projects Mac-hours, not USD
    assert {n for n, p in bo.items() if "think_switch" in p.data} == {"bo-qwen3-8b"}


def test_KG_10_profile_settings_carry_name_and_hash_into_the_record():
    p = get_profile("local-mac")
    rec = p.settings().record()
    assert rec["profile"] == "local-mac" and rec["profile_sha256"] == p.sha256
    assert rec["base_url"] == "localhost:11434" and rec["context_len"] == 16384 and rec["reasoning"] == "off"


@pytest.mark.parametrize(
    "extra",
    [
        'api_key = "x"\n',
        'hf_token = "x"\n',
        'notes = "sk-ant-api03-abcdefghijk"\n',
        'notes = "Bearer abc"\n',
        'extra_body = { secret = "x" }\n',
    ],
)
def test_KG_10_profiles_refuse_secrets(tmp_path, extra):
    with pytest.raises(ProfileError, match=r"secret|credential"):
        load_profiles(write(tmp_path, LOCAL + extra))


def test_KG_10_profiles_refuse_unknown_keys_float_money_and_bad_key_env(tmp_path):
    with pytest.raises(ProfileError, match="unknown keys"):
        load_profiles(write(tmp_path, LOCAL + "colour = 1\n"))
    priced = LOCAL + 'price_source = "x"\nprice_input_per_mtok = 1.5\nprice_output_per_mtok = "2"\n'
    with pytest.raises(ProfileError, match="decimal string"):
        load_profiles(write(tmp_path, priced))
    with pytest.raises(ProfileError, match="NAME"):
        load_profiles(write(tmp_path, LOCAL + 'key_env = "sk_live_value"\n'))
    with pytest.raises(ProfileError, match="schema"):
        p = tmp_path / "x.toml"
        p.write_text(LOCAL)
        load_profiles(p)


def test_KG_10_anthropic_profile_rules(tmp_path):
    base = '\n[profiles.f]\nbackend = "anthropic"\nmodel = "claude-opus-5-5"\nkey_env = "K"\n'
    with pytest.raises(ProfileError, match="effort"):
        load_profiles(write(tmp_path, base + 'reasoning = "adaptive"\n'))
    with pytest.raises(ProfileError, match="adaptive"):
        load_profiles(write(tmp_path, base + 'effort = "low"\nreasoning = "off"\n'))
    with pytest.raises(ProfileError, match="unknown keys"):  # the API takes no sampling parameters
        load_profiles(write(tmp_path, base + 'effort = "low"\nreasoning = "adaptive"\ntemperature = 0.0\n'))
    ok = load_profiles(write(tmp_path, base + 'effort = "low"\nreasoning = "adaptive"\n'))["f"].settings()
    assert ok.temperature is None and ok.top_p is None and ok.seed is None and ok.effort == "low"


def test_KG_10_planned_profile_refuses_to_run():
    with pytest.raises(ProfileError, match="PLANNED"):
        make_llm(get_profile("explorer-vllm"))


def test_KG_10_frontier_price_is_decimal_and_cap_ships_unset():
    p = get_profile("frontier-claude")
    assert p.price() == (Decimal("4.00"), Decimal("20.00")) and p.spend_cap() is None
    assert "VERIFY" in p.data["price_source"]


def test_KG_10_make_llm_picks_the_backend_and_reads_the_key_from_env_only():
    local = make_llm(get_profile("local-mac"), digest_fetch=lambda m, u: "d" * 64)
    assert isinstance(local, OpenAICompatLlm) and local.settings.digest == "d" * 64
    frontier = make_llm(get_profile("frontier-claude"), env={"SL_FRONTIER_API_KEY": "test-key-not-real"})
    assert isinstance(frontier, AnthropicLlm)
    assert "test-key-not-real" not in repr(frontier.settings.record())
    with pytest.raises(MissingApiKey, match="SL_FRONTIER_API_KEY"):
        make_llm(get_profile("frontier-claude"), env={})


def test_KG_10_ollama_digest_pinned_mismatch_refuses(tmp_path):
    body = LOCAL + 'digest_source = "ollama"\ndigest = "' + "a" * 64 + '"\n'
    p = load_profiles(write(tmp_path, body))["p"]
    assert resolved_settings(p, digest_fetch=lambda m, u: "a" * 64).digest == "a" * 64
    with pytest.raises(DigestMismatch, match="pinned"):
        resolved_settings(p, digest_fetch=lambda m, u: "b" * 64)
    assert check_digest("m", "", "c" * 64) == "c" * 64  # unpinned: record what was served


def test_KG_10_served_digest_reads_the_native_tags_api():
    seen = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(str(req.url))
        return httpx2.Response(
            200, json={"models": [{"name": "sl-qwen3-8b-16k:latest", "model": "sl-qwen3-8b-16k", "digest": "e" * 64}]}
        )

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    assert served_digest("sl-qwen3-8b-16k", "http://localhost:11434/v1", http_client=client) == "e" * 64
    assert seen == ["http://localhost:11434/api/tags"] and api_root("http://h:1/v1/") == "http://h:1"
    with pytest.raises(DigestMismatch, match="not pulled"):
        served_digest("absent", "http://localhost:11434/v1", http_client=client)


HOSTED = """
[profiles.h]
backend = "openai_compat"
base_url_env = "H_URL"
key_env = "H_KEY"
spend_cap_usd = ""
"""


def test_KG_10_committed_hosted_profile_is_planned_capped_and_env_only():
    p = get_profile("hosted-openweight")
    assert p.hosted and p.planned and p.spend_cap() is None
    assert "base_url" not in p.data and p.data["base_url_env"] == "SL_HOSTED_OPENWEIGHT_BASE_URL"
    with pytest.raises(ProfileError, match="PLANNED"):
        make_llm(p, env={"SL_HOSTED_OPENWEIGHT_BASE_URL": "https://x", "SL_HOSTED_OPENWEIGHT_API_KEY": "k"})


@pytest.mark.parametrize("alias", ["org/model:latest", "model-latest", "model@stable", "m-preview", "current"])
def test_KG_10_hosted_model_refuses_mutable_alias(tmp_path, alias):
    assert mutable_alias(alias)
    body = HOSTED + f'model = "{alias}"\nrevision = "2026-11-20"\nprice_source = "x"\n'
    body += 'price_input_per_mtok = "0.20"\nprice_output_per_mtok = "0.60"\n'
    with pytest.raises(ProfileError, match="mutable alias"):
        load_profiles(write(tmp_path, body))


def test_KG_10_hosted_profile_rules(tmp_path):
    with pytest.raises(ProfileError, match="base_url_env, not a literal"):
        load_profiles(write(tmp_path, HOSTED + 'model = ""\nbase_url = "https://x"\n'))
    with pytest.raises(ProfileError, match="spend_cap_usd"):
        load_profiles(write(tmp_path, HOSTED.replace('spend_cap_usd = ""\n', "") + 'model = ""\n'))
    with pytest.raises(ProfileError, match="immutable revision"):
        load_profiles(write(tmp_path, HOSTED + 'model = "org/model-8b-2026-11-20"\n'))
    with pytest.raises(ProfileError, match="priced"):
        load_profiles(write(tmp_path, HOSTED + 'model = "org/model-8b"\nrevision = "2026-11-20"\n'))
    assert not mutable_alias("org/model-8b-instruct") and not mutable_alias("2026-11-20")


def test_KG_10_hosted_make_llm_reads_endpoint_and_key_from_env_only(tmp_path):
    body = HOSTED + 'model = "org/model-8b"\nrevision = "2026-11-20"\nprice_source = "x (VERIFY)"\n'
    body += 'price_input_per_mtok = "0.20"\nprice_output_per_mtok = "0.60"\n'
    p = load_profiles(write(tmp_path, body))["h"]
    with pytest.raises(ProfileError, match="H_URL"):
        make_llm(p, env={"H_KEY": "k"})
    with pytest.raises(ProfileError, match="H_KEY"):
        make_llm(p, env={"H_URL": "https://api.example.test/v1"})
    llm = make_llm(p, env={"H_URL": "https://api.example.test/v1", "H_KEY": "test-key-not-real"})
    assert isinstance(llm, OpenAICompatLlm) and llm.settings.base_url == "https://api.example.test/v1"
    assert "test-key-not-real" not in repr(llm.settings.record())


def test_SH_07_served_digest_untagged_name_means_latest_S20_T_AI_01():
    """Real Ollama /api/tags reports ':latest' in both name and model (Kunal's Mac re-run, #202)."""
    tags = {
        "models": [
            {"name": "sl-qwen3-8b-16k:latest", "model": "sl-qwen3-8b-16k:latest", "digest": "e" * 64},
            {"name": "qwen3:4b", "model": "qwen3:4b", "digest": "f" * 64},
            {"name": "reg.local:5000/team/m:latest", "model": "reg.local:5000/team/m:latest", "digest": "1" * 64},
        ]
    }
    client = httpx2.Client(transport=httpx2.MockTransport(lambda req: httpx2.Response(200, json=tags)))
    url = "http://localhost:11434/v1"
    assert served_digest("sl-qwen3-8b-16k", url, http_client=client) == "e" * 64  # untagged == :latest
    assert served_digest("sl-qwen3-8b-16k:latest", url, http_client=client) == "e" * 64
    assert served_digest("qwen3:4b", url, http_client=client) == "f" * 64
    assert served_digest("reg.local:5000/team/m", url, http_client=client) == "1" * 64  # port isn't a tag
    for wrong in ("qwen3:8b", "qwen3", "sl-qwen3-8b-16k:q4"):  # an explicit other tag never matches
        with pytest.raises(DigestMismatch, match="not pulled"):
            served_digest(wrong, url, http_client=client)
