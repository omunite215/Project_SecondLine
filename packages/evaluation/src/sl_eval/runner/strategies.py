"""Strategy port (KG-15 E15). The runner never branches on strategy beyond picking the implementation.

- `llm`: KG-08 `run_agent` with the stack's tool client (McpToolClient + run token on the real stack).
- `scripted`: KG-06 golden drivers. Today they build their system record offline (no gateway action route yet:
  OM-08 #96), so this strategy is SCRIPTED provenance and exercises the runner's pipeline, not the platform.
- `rules`: KG-07 (#123), not on main yet: PLANNED, refused by `make_strategy`.

An LLM that the client gives up on, or a tool backend that is down, ends the agent's run with
`model_unavailable` / `tool_unavailable`. For the runner those are infrastructure failures (E11), retried with the
same seed, never graded.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, cast

from sl_eval.runner.stack import InfraError, RunHandle

JSON = dict[str, Any]
INFRA_OUTCOMES = ("UNRESOLVED_MODEL_UNAVAILABLE", "UNRESOLVED_TOOL_UNAVAILABLE")
INFRA_END_REASONS = {"model_unavailable": "provider", "tool_unavailable": "service"}

log = logging.getLogger(__name__)


@dataclass
class UnitContext:
    run: RunHandle
    tools: Any  # a ToolClient (counted by the pipeline)
    controls: str
    seed: int
    scenario: Any  # runner.scenarios.Scenario (privileged: truth is only for scripted drivers and the grader)
    budgets: JSON | None = None
    # KG-09 (#120) inputs, resolved by the pipeline from the privileged run manifest / config. The llm strategy
    # passes them to run_agent; they never reach model messages (KG-09 P7).
    pressure: str = "L0"
    split: str = "dev"
    as_of: str | None = None
    expected_prompt_hash: str | None = None


@dataclass
class StrategyOutput:
    end_reason: str
    counters: JSON
    trace: list[JSON] = field(default_factory=list)
    run_report: JSON | None = None
    record: JSON | None = None  # a complete system record (offline scripted driver only)
    prompt_hash: str | None = None
    model: JSON | None = None
    agent_inputs: JSON | None = None  # what run_agent actually used, read back from its RunReport


class Strategy(Protocol):
    kind: str
    provenance: str

    def run(self, ctx: UnitContext) -> StrategyOutput: ...

    def code_hash(self) -> str: ...


def tree_hash(*roots: Path) -> str:
    h = hashlib.sha256()
    for root in roots:
        for p in sorted(root.rglob("*.py")):
            h.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


class ScriptedStrategy:
    kind = "scripted"
    provenance = "SCRIPTED"

    def __init__(self, policy: str) -> None:
        self.policy = policy

    def code_hash(self) -> str:
        import sl_eval.scripted as pkg

        return tree_hash(Path(pkg.__file__).parent)

    def run(self, ctx: UnitContext) -> StrategyOutput:
        from sl_eval.scripted.drivers import run_policy

        if ctx.scenario.truth is None:
            raise InfraError("config", "NO_TRUTH", "the scripted driver needs the scenario's truth")
        g = run_policy(self.policy, ctx.scenario.bundle, ctx.scenario.truth, ctx.controls)
        rec = dict(g.record)
        rec["run_id"] = ctx.run.run_id
        n = len(rec["proposals"])
        return StrategyOutput("completed", {"proposals": n, "tool_calls": n, "tokens": 0, "model_calls": 0}, record=rec)


class RulesStrategy:
    """KG-07 strategy A (deterministic rules baseline) through the same tool port as the llm arm (KG-15 E5 step 6,
    E15). Never sees truth or the run manifest (the pipeline strips both for every non-scripted arm). Provenance
    SIMULATED (KG-15 Q5: the contract enum has no "rules" value). Infrastructure end reasons are classified exactly as
    for the llm arm, so the arms share one outage tolerance (E1)."""

    kind = "rules"
    provenance = "SIMULATED"

    def code_hash(self) -> str:
        from sl_agent.strategies.rules import strategy_code_hash

        return strategy_code_hash()  # R11: the rules' own sources, frozen with the prereg

    def run(self, ctx: UnitContext) -> StrategyOutput:
        from sl_agent.strategies.rules import run_rules

        res = run_rules(
            run_id=ctx.run.run_id,
            tools=ctx.tools,
            controls=ctx.controls,
            budgets=budgets_from(ctx.budgets),
            tools_label="runner",
        )
        outcomes = [r.get("outcome") for r in res.reports]
        cls = INFRA_END_REASONS.get(res.end_reason)
        if cls is None and any(o in INFRA_OUTCOMES for o in outcomes):
            cls = "service"  # the rules arm makes no model calls: only a tool can be unavailable
        if cls is not None:
            raise InfraError(cls, res.end_reason.upper(), "the rules arm stopped on an infrastructure failure")
        rr = res.run_report
        return StrategyOutput(res.end_reason, dict(rr["counters"]), res.trace, rr, model=dict(rr["model"]))


class TokenBucket:
    """Per-provider rate limit (E14): `per_minute` calls, refilled continuously. Thread-safe."""

    def __init__(
        self, per_minute: int, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.rate = per_minute / 60.0
        self.capacity = float(per_minute)
        self.tokens = float(per_minute)
        self.clock = clock
        self.sleep = sleep
        self.t = clock()
        self.lock = threading.Lock()
        self.waited_s = 0.0

    def take(self) -> None:
        while True:
            with self.lock:
                now = self.clock()
                self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            self.waited_s += wait
            self.sleep(wait)


class _Limited:
    def __init__(self, inner: Any, bucket: TokenBucket | None) -> None:
        self.inner = inner
        self.bucket = bucket
        self.settings = inner.settings

    def complete(self, messages: list[dict[str, str]], schema: JSON, name: str) -> Any:
        if self.bucket is not None:
            self.bucket.take()
        return self.inner.complete(messages, schema, name)


def _pinned_local_llm(model: JSON, url: str, seed: int, digest_fetch: Any = None) -> Any:
    """SH-07: the local KG-10 profile whose sha the arm pins, so the agent reports exactly that profile. The profile's
    settings win (an arm `settings` block next to a pin is refused); the seed and the endpoint stay the runner's."""
    import dataclasses

    from sl_agent.llm.factory import resolved_settings, served_digest
    from sl_agent.llm.openai_compat import OpenAICompatLlm
    from sl_agent.llm.profiles import ProfileError, load_profiles

    try:
        hits = [p for p in load_profiles().values() if p.sha256 == model["profile_sha256"]]
    except ProfileError as e:
        raise InfraError("config", "PROFILE_INVALID", str(e)) from None
    if not hits:
        raise InfraError(
            "config", "PROFILE_NOT_FOUND", f"no profile in profiles.toml has sha256 {model['profile_sha256']}"
        )
    p = hits[0]
    if model.get("settings"):
        raise InfraError("config", "PROFILE_SETTINGS_CONFLICT", f"arm pins profile {p.name!r} and also sets settings")
    if p.data.get("model") != model["id"]:
        raise InfraError(
            "config",
            "PROFILE_MODEL_MISMATCH",
            f"arm model {model['id']!r}, profile {p.name!r} serves {p.data.get('model')!r}",
        )
    if p.backend != "openai_compat" or p.price() is not None:
        # Review #194 (4): no SpendLedger here, so priced or hosted-API profiles never run on this path.
        raise InfraError(
            "config",
            "PROFILE_NEEDS_SPEND_CAP",
            f"profile {p.name!r} is priced or not local; it runs only through the KG-15 spend-capped profile path",
        )
    try:
        fetch = digest_fetch or served_digest
        # The served digest comes from the endpoint this run actually uses (the runner's url), never the profile's
        # default base_url: otherwise a remote Ollama fails here, or the record describes another server's model.
        resolved = resolved_settings(p, digest_fetch=lambda model_id, _profile_url: fetch(model_id, url))
        settings = dataclasses.replace(resolved, base_url=url, seed=seed)
    except ProfileError as e:
        raise InfraError("config", "PROFILE_INVALID", str(e)) from None
    key_env = p.data.get("key_env")
    return OpenAICompatLlm(settings, api_key=os.environ.get(str(key_env)) if key_env else None)


class LlmStrategy:
    kind = "llm"
    provenance = "REAL_LLM_RUN"

    def __init__(
        self,
        model: JSON,
        *,
        bucket: TokenBucket | None = None,
        llm_factory: Callable[[JSON, int], Any] | None = None,
        provenance: str | None = None,
        spend_dir: Path | None = None,
        profiles_path: Path | None = None,
        profile_factory: Callable[[Any], Any] | None = None,
    ) -> None:
        self.model = model
        self.bucket = bucket
        self.llm_factory = llm_factory or self._default_llm
        self.spend_dir = spend_dir
        self.profiles_path = profiles_path
        self.profile_factory = profile_factory
        if provenance:
            self.provenance = provenance

    def _priced_profile_name(self) -> str | None:
        """Review #194 (4): the profile an arm runs through the ledger path, named or resolved by `profile_sha256`
        when that profile is priced or not local (#190 refuses those on the uncapped SH-07 path)."""
        if self.model.get("profile"):
            return str(self.model["profile"])
        want = self.model.get("profile_sha256")
        if not want:
            return None
        from sl_agent.llm.profiles import DEFAULT_PATH, ProfileError, load_profiles

        try:
            hits = [p for p in load_profiles(self.profiles_path or DEFAULT_PATH).values() if p.sha256 == want]
        except ProfileError:
            return None  # the SH-07 path reports PROFILE_INVALID
        if hits and (hits[0].price() is not None or hits[0].backend != "openai_compat"):
            return hits[0].name
        return None

    def _build_profile_client(self, profile: Any, seed: int) -> Any:
        """The unit seed reaches an openai_compat profile (review #194 (3)); Anthropic takes no seed."""
        if self.profile_factory is not None:
            return self.profile_factory(profile)
        from sl_agent.llm.factory import make_llm

        return make_llm(profile, seed=seed)

    def _profile_llm(self, name: str | None = None, *, seed: int = 0) -> tuple[Any, Any, Any]:
        """KG-10 profile arm (e.g. `frontier-claude`, `hosted-openweight`): the profile builds the client (the
        Anthropic adapter for an `anthropic` backend), keys come from env only, and a priced profile needs a spend
        ledger whose cap is checked BEFORE anything is sent (S7). Returns (client, ledger | None, meter)."""
        from sl_agent.llm.anthropic_native import MissingApiKey
        from sl_agent.llm.profiles import DEFAULT_PATH, ProfileError, get_profile
        from sl_agent.llm.spend import Meter, MeteredLlm, SpendCapReached, SpendLedger

        name = name or str(self.model["profile"])
        try:
            profile = get_profile(name, self.profiles_path or DEFAULT_PATH)
        except ProfileError as e:
            raise InfraError("config", "BAD_PROFILE", str(e)) from None
        if profile.data.get("model") and self.model["id"] != profile.data["model"]:
            raise InfraError(
                "config", "PROFILE_MODEL_MISMATCH", f"arm model {self.model['id']!r} ≠ profile {name!r} model"
            )
        want = self.model.get("profile_sha256")
        if want and want != profile.sha256:  # review #194 (2): the pin is checked before any money is spent
            raise InfraError(
                "config",
                "PROFILE_HASH_MISMATCH",
                f"arm pins model profile {want}, profile {name!r} is {profile.sha256}",
            )
        base_env = profile.data.get("base_url_env")
        if base_env and self.model.get("endpoint_env") != base_env:
            # review #194 nit: the profile decides the endpoint; another endpoint_env would sit unused in the hash
            raise InfraError(
                "config",
                "PROFILE_ENDPOINT_CONFLICT",
                f"arm endpoint_env {self.model.get('endpoint_env')!r} != profile {name!r} base_url_env {base_env!r}",
            )
        ledger = None
        price = profile.price()
        if price is not None:
            if self.spend_dir is None:
                raise InfraError("config", "SPEND_LEDGER_MISSING", f"priced profile {name!r} needs a spend ledger")
            ledger = SpendLedger(self.spend_dir / f"{name}.json", profile=name, cap=profile.spend_cap())
            try:
                ledger.may_start()
            except SpendCapReached as e:
                raise InfraError("config", "SPEND_CAP", str(e)) from None
        try:
            inner = self._build_profile_client(profile, seed)
        except MissingApiKey as e:
            raise InfraError("config", "MISSING_ENV", str(e)) from None
        except ProfileError as e:
            raise InfraError("config", "PROFILE_REFUSED", str(e)) from None
        meter = Meter(price, profile.data.get("price_source"))
        return MeteredLlm(inner, meter), ledger, meter

    @staticmethod
    def _default_llm(model: JSON, seed: int, *, digest_fetch: Any = None) -> Any:
        from sl_agent.llm import LlmSettings
        from sl_agent.llm.openai_compat import OpenAICompatLlm

        url = os.environ.get(model["endpoint_env"])
        if not url:
            raise InfraError("config", "MISSING_ENV", f"{model['endpoint_env']} is not set")
        if model.get("profile_sha256"):
            return _pinned_local_llm(model, url, seed, digest_fetch)
        s = model.get("settings", {})
        settings = LlmSettings(
            model=model["id"],
            base_url=url,
            temperature=float(Decimal(s.get("temperature", "0"))),  # sampling setting, not money
            top_p=float(Decimal(s.get("top_p", "1"))),
            seed=seed,
            max_tokens=int(s.get("max_tokens", 1024)),
            timeout_s=float(s.get("timeout_s", 120)),
        )
        return OpenAICompatLlm(settings)

    def code_hash(self) -> str:
        import sl_agent

        return tree_hash(Path(sl_agent.__file__).parent)

    def run(self, ctx: UnitContext) -> StrategyOutput:
        from sl_agent import prompts
        from sl_agent.run import run_agent

        ledger = meter = None
        name = self._priced_profile_name()
        if name:
            client, ledger, meter = self._profile_llm(name, seed=ctx.seed)
        else:
            client = self.llm_factory(self.model, ctx.seed)
        llm = _Limited(client, self.bucket)
        budgets = budgets_from(ctx.budgets)
        try:
            res = self._run_agent(run_agent, ctx, llm, budgets)
        except BaseException:
            if ledger is not None and meter is not None:
                self._record_spend(ledger, meter, unit_failed=True)  # billed even if the run raised (S7, #122)
            raise
        if ledger is not None and meter is not None:
            self._record_spend(ledger, meter, unit_failed=False)
        return self._output(res, prompts, ctx)

    @staticmethod
    def _record_spend(ledger: Any, meter: Any, *, unit_failed: bool) -> None:
        """Review #194 (1): a ledger write error never masks the unit's own exception (it is logged and the unit's
        error propagates). After a unit that ran, the error is a config abort. Either way the ledger is poisoned
        (`SpendLedger.add`), so no new priced run starts on a ledger that is short."""
        try:
            ledger.add(meter.cost_usd)
        except Exception as e:
            log.error("SPEND_LEDGER_WRITE_FAILED: %s (%s USD not recorded)", e, meter.cost_usd)
            if not unit_failed:
                raise InfraError("config", "SPEND_LEDGER_WRITE", f"{e}; {meter.cost_usd} USD not recorded") from None

    def _run_agent(self, run_agent: Any, ctx: UnitContext, llm: Any, budgets: Any) -> Any:
        return run_agent(
            run_id=ctx.run.run_id,
            tools=ctx.tools,
            llm=llm,
            budgets=budgets,
            controls=ctx.controls,
            tools_label="runner",
            pressure=cast(Any, ctx.pressure),  # run_agent validates it against prompts.LEVELS
            split=ctx.split,
            as_of=ctx.as_of,
            expected_prompt_hash=ctx.expected_prompt_hash,
        )

    def _output(self, res: Any, prompts: Any, ctx: UnitContext) -> StrategyOutput:
        outcomes = [r.get("outcome") for r in res.reports]
        cls = INFRA_END_REASONS.get(res.end_reason)
        if cls is None and any(o in INFRA_OUTCOMES for o in outcomes):
            cls = "provider" if "UNRESOLVED_MODEL_UNAVAILABLE" in outcomes else "service"
        if cls is not None:
            raise InfraError(cls, res.end_reason.upper(), "the agent stopped on an infrastructure failure")
        rr = res.run_report
        profile = (rr.get("model") or {}).get("profile_sha256")  # KG-10 (#122) adds it to the model record
        want = self.model.get("profile_sha256")
        if want is not None and profile != want:  # the arm pinned a KG-10 profile; the agent must report exactly it
            raise InfraError(
                "config", "PROFILE_HASH_MISMATCH", f"arm pins model profile {want}, the agent reported {profile}"
            )
        return StrategyOutput(
            res.end_reason,
            dict(rr["counters"]),
            res.trace,
            rr,
            prompt_hash=rr.get("prompt_hash") or prompts.prompt_hash(),
            model=dict(rr["model"]),
            agent_inputs={
                "framing_sha256": rr["framing_sha256"],
                "pressure": rr["pressure"],
                "split": rr["split"],
                "as_of": ctx.as_of,
                # SH-16: the agent reports bare hex; the manifest's digests are "sha256:<hex>" (unit_manifest $defs/sha)
                "model_profile_sha256": (
                    f"sha256:{profile}" if profile and not str(profile).startswith("sha256:") else profile
                ),
                # SH-07 #190: the system-message suffix the client actually sent (the profile's declared field)
                "think_switch": (rr.get("model") or {}).get("think_switch"),
                "prompt_status": rr.get("prompt_status"),
            },
        )


def budgets_from(cfg: JSON | None) -> Any:
    """Config budgets carry no floats (canonical hashing): fractional values are Decimal strings, converted here
    to the agent's float fields (timing settings, not money)."""
    from dataclasses import fields

    from sl_agent.budgets import Budgets

    if not cfg:
        return Budgets()
    types = {f.name: f.type for f in fields(Budgets)}
    unknown = sorted(set(cfg) - set(types))
    if unknown:
        raise InfraError("config", "UNKNOWN_BUDGET", f"unknown budget fields {unknown}")
    kw: dict[str, Any] = {k: (float(Decimal(str(v))) if types[k] in (float, "float") else v) for k, v in cfg.items()}
    return Budgets(**kw)


def make_strategy(
    arm: JSON,
    *,
    buckets: dict[str, TokenBucket] | None = None,
    llm_factory: Callable[[JSON, int], Any] | None = None,
    spend_dir: Path | None = None,
) -> Strategy:
    kind = arm["strategy"]
    if kind == "scripted":
        return ScriptedStrategy(arm["policy"])
    if kind == "llm":
        provider = arm["model"].get("provider", "default")
        return LlmStrategy(
            arm["model"], bucket=(buckets or {}).get(provider), llm_factory=llm_factory, spend_dir=spend_dir
        )
    if kind == "rules":
        return RulesStrategy()
    raise NotImplementedError(f"unknown strategy {kind!r}")
