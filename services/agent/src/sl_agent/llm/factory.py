"""`make_llm(profile)` (KG-10 S2): the one place a profile becomes a client. Every backend returns the same
`LlmReply`, so the graph never knows which arm it is talking to."""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable, Mapping

from sl_agent.llm import LlmClient, LlmSettings
from sl_agent.llm.anthropic_native import AnthropicLlm
from sl_agent.llm.ollama import check_digest, served_digest
from sl_agent.llm.openai_compat import OpenAICompatLlm
from sl_agent.llm.profiles import Profile, ProfileError


def resolved_settings(profile: Profile, *, digest_fetch: Callable[[str, str], str] = served_digest) -> LlmSettings:
    """Settings with the served digest filled in (Ollama), refusing a PLANNED profile or a pinned-digest mismatch."""
    if profile.planned:
        raise ProfileError(f"profile {profile.name!r} is PLANNED: no model chosen yet (KG-10 bake-off / Q2)")
    settings = profile.settings()
    if profile.data.get("digest_source") == "ollama":
        served = digest_fetch(settings.model, settings.base_url)
        settings = dataclasses.replace(
            settings, digest=check_digest(settings.model, profile.data.get("digest"), served)
        )
    return settings


def make_llm(
    profile: Profile,
    *,
    env: Mapping[str, str] | None = None,
    digest_fetch: Callable[[str, str], str] = served_digest,
    seed: int | None = None,
) -> LlmClient:
    """`seed`: the runner's per-unit seed (review #194 (3)); it overrides the profile's seed for openai_compat only
    (Anthropic takes none). The profile's sha256 is unchanged: the seed is a run input, recorded in the manifest."""
    settings = resolved_settings(profile, digest_fetch=digest_fetch)
    if seed is not None and profile.backend == "openai_compat":
        settings = dataclasses.replace(settings, seed=seed)
    env = os.environ if env is None else env
    if profile.backend == "anthropic":
        return AnthropicLlm(
            settings, key_env=str(profile.data["key_env"]), rate_limit_rpm=profile.data.get("rate_limit_rpm"), env=env
        )
    key_env = profile.data.get("key_env")
    if profile.hosted:
        url_env = str(profile.data["base_url_env"])
        if not env.get(url_env):
            raise ProfileError(f"profile {profile.name!r}: set {url_env} (the hosted endpoint) in your own shell")
        if not env.get(str(key_env)):
            raise ProfileError(f"profile {profile.name!r}: set {key_env} in your own shell (never in a file)")
        settings = dataclasses.replace(settings, base_url=str(env[url_env]))
    return OpenAICompatLlm(settings, api_key=env.get(str(key_env)) if key_env else None)
