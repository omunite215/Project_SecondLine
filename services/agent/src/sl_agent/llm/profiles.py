"""Model profiles (KG-10 S1): one switch picks the arm. `experiments/models/profiles.toml` holds named profiles;
`--profile <name>` on `sl_agent run-dev` (and in the KG-15 runner) selects one.

Fail closed:
- unknown keys, a wrong backend or a missing required field refuse the whole file;
- a profile never holds a secret. It names the environment variable that holds its key (`key_env`); a key-like
  field name or a credential-looking value anywhere in the file refuses it;
- a PLANNED profile (model not chosen yet) loads, so it can be listed and hashed, but `make_llm` refuses it.

The profile's sha256 (canonical JSON of its table) goes into every trace event and the RunReport, so a run says
exactly which settings produced it.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sl_agent.llm import LlmSettings

SCHEMA = "sl-model-profiles/1"
BACKENDS = ("openai_compat", "anthropic")
REASONING = ("off", "on", "adaptive")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# SH-07 review #190: model-visible prompt suffixes a profile may declare. An allowlist, not free text, so the field
# can never carry instructions; adding one is a reviewed code change and changes profile_sha256 where it is used.
THINK_SWITCHES = ("/no_think",)

DEFAULT_PATH = Path(__file__).resolve().parents[5] / "experiments" / "models" / "profiles.toml"

_COMMON = {
    "backend",
    "model",
    "status",
    "use",
    "max_tokens",
    "timeout_s",
    "max_retries",
    "reasoning",
    "context_len",
    "key_env",
    "price_input_per_mtok",
    "price_output_per_mtok",
    "price_source",
    "spend_cap_usd",
    "rate_limit_rpm",
    "notes",
}
_OPENAI = {
    "base_url",
    "temperature",
    "top_p",
    "seed",
    "digest",
    "digest_source",
    "revision",
    "image_sha256",
    "tool_call_parser",
    "extra_body",
    "base_url_env",
    "provider",
    "think_switch",
}
_ANTHROPIC = {"effort"}
ALLOWED = {"openai_compat": _COMMON | _OPENAI, "anthropic": _COMMON | _ANTHROPIC}

# Whole underscore-separated words, so `max_tokens` is fine and `api_key` / `hf_token` / `secret` are not.
_SECRET_KEY = re.compile(r"(?i)^(.*_)?(api_?key|key|secret|password|passwd|bearer|token|credentials?)(_.*)?$")
_SECRET_VALUE = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|sk-ant-|hf_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|Bearer\s)")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
# A hosted model id or revision that a provider can silently re-point (Kunal's #173 sign-off: immutable revisions only).
_MUTABLE_ALIAS = re.compile(r"(?i)(^|[\W_])(latest|stable|current|default|preview)($|[\W_])")


def mutable_alias(value: str) -> bool:
    """True when a model id / revision is a moving alias (latest, stable, current, default, preview)."""
    return bool(_MUTABLE_ALIAS.search(value))


class ProfileError(ValueError):
    """The profiles file or a profile is invalid; nothing runs."""


@dataclass(frozen=True)
class Profile:
    name: str
    data: dict[str, Any]
    sha256: str

    @property
    def backend(self) -> str:
        return str(self.data["backend"])

    @property
    def status(self) -> str:
        return str(self.data.get("status", "PLANNED"))

    @property
    def hosted(self) -> bool:
        """An OpenAI-compatible endpoint named by env (hosted open-weight arm; Kunal's #173 sign-off)."""
        return "base_url_env" in self.data

    @property
    def planned(self) -> bool:
        """No model chosen yet (Explorer candidates wait for the GPU check; the bake-off picks)."""
        return not self.data.get("model")

    def price(self) -> tuple[Decimal, Decimal] | None:
        """USD per million input / output tokens, or None for an unpriced (local or GPU-hour) arm."""
        if "price_input_per_mtok" not in self.data:
            return None
        return Decimal(self.data["price_input_per_mtok"]), Decimal(self.data["price_output_per_mtok"])

    def spend_cap(self) -> Decimal | None:
        """None = unset. A priced profile with no cap refuses to start a run (S7)."""
        raw = self.data.get("spend_cap_usd", "")
        return Decimal(raw) if raw else None

    def settings(self) -> LlmSettings:
        d = self.data
        anthropic = self.backend == "anthropic"
        return LlmSettings(
            model=str(d["model"]),
            base_url=str(d.get("base_url", "https://api.anthropic.com" if anthropic else "")),
            temperature=None if anthropic else float(d.get("temperature", 0.0)),
            top_p=None if anthropic else float(d.get("top_p", 1.0)),
            seed=None if anthropic else d.get("seed"),
            max_tokens=int(d.get("max_tokens", 1024)),
            timeout_s=float(d.get("timeout_s", 120.0)),
            max_retries=int(d.get("max_retries", 3)),
            backend=self.backend,
            profile=self.name,
            profile_sha256=self.sha256,
            reasoning=str(d.get("reasoning", "off")),
            effort=d.get("effort"),
            context_len=d.get("context_len"),
            digest=d.get("digest") or d.get("revision") or None,
            extra_body=d.get("extra_body"),
            think_switch=d.get("think_switch"),
        )


def profile_sha256(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _walk(obj: Any, path: str) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k != "key_env" and _SECRET_KEY.search(str(k)):
                raise ProfileError(f"{path}.{k}: profiles hold no secrets; name the env var in key_env")
            _walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _walk(v, f"{path}[{i}]")
    elif isinstance(obj, str) and _SECRET_VALUE.search(obj):
        raise ProfileError(f"{path}: value looks like a credential; profiles hold no secrets")


def _check(name: str, d: dict[str, Any]) -> None:
    backend = d.get("backend")
    if backend not in BACKENDS:
        raise ProfileError(f"{name}: backend must be one of {BACKENDS}")
    unknown = sorted(set(d) - ALLOWED[backend])
    if unknown:
        raise ProfileError(f"{name}: unknown keys {unknown} for backend {backend}")
    if "model" not in d:
        raise ProfileError(f"{name}: model is required (empty string = PLANNED)")
    if d.get("reasoning", "off") not in REASONING:
        raise ProfileError(f"{name}: reasoning must be one of {REASONING}")
    if "think_switch" in d and d["think_switch"] not in THINK_SWITCHES:
        raise ProfileError(f"{name}: think_switch must be one of {THINK_SWITCHES} (omit it for no switch)")
    if "key_env" in d and not _ENV_NAME.match(str(d["key_env"])):
        raise ProfileError(f"{name}: key_env must be an environment variable NAME, not a value")
    prices = [k for k in ("price_input_per_mtok", "price_output_per_mtok") if k in d]
    if prices and len(prices) != 2:
        raise ProfileError(f"{name}: give both input and output prices, or neither")
    for k in (*prices, "spend_cap_usd"):
        if k in d and d[k] != "":
            if not isinstance(d[k], str):
                raise ProfileError(f"{name}.{k}: money is a decimal string, never a float")
            try:
                if Decimal(d[k]) < 0:
                    raise ProfileError(f"{name}.{k}: must be ≥ 0")
            except InvalidOperation:
                raise ProfileError(f"{name}.{k}: not a decimal") from None
    if prices and "price_source" not in d:
        raise ProfileError(f"{name}: a priced profile names its price_source (and the date checked)")
    if backend == "anthropic":
        if d.get("effort") not in EFFORTS:
            raise ProfileError(f"{name}: an anthropic profile sets effort to one of {EFFORTS}")
        if d.get("reasoning") != "adaptive":
            # The current Claude models always think (adaptive); `off` would be a false record.
            raise ProfileError(f"{name}: anthropic profiles record reasoning = 'adaptive'")
        if "key_env" not in d:
            raise ProfileError(f"{name}: an anthropic profile names key_env")
    elif "base_url_env" in d:
        _check_hosted(name, d)
    elif not d.get("base_url"):
        raise ProfileError(f"{name}: an openai_compat profile needs base_url")


def _check_hosted(name: str, d: dict[str, Any]) -> None:
    """Hosted open-weight profile (Kunal signed #173, 2026-12-13): endpoint and key come from env names only; a
    priced, capped arm; once a model is chosen it is pinned to an immutable revision, never a moving alias."""
    if d.get("base_url"):
        raise ProfileError(f"{name}: a hosted profile names base_url_env, not a literal base_url")
    for k in ("base_url_env", "key_env"):
        if not _ENV_NAME.match(str(d.get(k, ""))):
            raise ProfileError(f"{name}: a hosted profile names {k} as an environment variable NAME")
    if "spend_cap_usd" not in d:
        raise ProfileError(f"{name}: a hosted profile carries spend_cap_usd (empty = unset, refuses to run)")
    if d.get("model"):
        if not d.get("revision"):
            raise ProfileError(f"{name}: a chosen hosted model pins an immutable revision/date")
        for k in ("model", "revision"):
            if mutable_alias(str(d[k])):
                raise ProfileError(f"{name}.{k}: {d[k]!r} is a mutable alias; pin an immutable revision")
        if "price_input_per_mtok" not in d:
            raise ProfileError(f"{name}: a chosen hosted model is priced (price_* + price_source)")


def load_profiles(path: Path = DEFAULT_PATH) -> dict[str, Profile]:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ProfileError(f"cannot read {path}: {e}") from None
    if raw.get("schema") != SCHEMA:
        raise ProfileError(f"{path}: schema must be {SCHEMA!r}")
    if set(raw) - {"schema", "profiles"}:
        raise ProfileError(f"{path}: unknown top-level keys {sorted(set(raw) - {'schema', 'profiles'})}")
    _walk(raw, "profiles.toml")
    out: dict[str, Profile] = {}
    for name, d in raw.get("profiles", {}).items():
        if not isinstance(d, dict):
            raise ProfileError(f"{name}: a profile is a table")
        _check(name, d)
        out[name] = Profile(name, d, profile_sha256(d))
    if not out:
        raise ProfileError(f"{path}: no profiles")
    return out


def get_profile(name: str, path: Path = DEFAULT_PATH) -> Profile:
    profiles = load_profiles(path)
    if name not in profiles:
        raise ProfileError(f"unknown profile {name!r}; known: {sorted(profiles)}")
    return profiles[name]
