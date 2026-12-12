"""`python -m sl_agent run-dev --bundle <dev bundle> --out <dir> [--model qwen3:8b]` (KG-08 T-AI-01).

Runs the agent on ONE agent-visible dev WorldBundle against the bundle-backed FakeToolClient: a REAL LLM RUN with
SIMULATED tools. The real path (MCP adapter → gateway → ledger) is the runner's (KG-15) once the stack is on main.
Refuses eval/blind/truth paths (golden rule 5; .claude/rules/experiment-integrity.md)."""

from __future__ import annotations

import argparse
import json
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError
from sl_contracts._generated.scenario.world_bundle import WorldBundle

from sl_agent.budgets import Budgets
from sl_agent.llm import LlmClient, LlmSettings
from sl_agent.llm.anthropic_native import MissingApiKey
from sl_agent.llm.factory import make_llm
from sl_agent.llm.ollama import DigestMismatch
from sl_agent.llm.openai_compat import OpenAICompatLlm
from sl_agent.llm.profiles import DEFAULT_PATH, Profile, ProfileError, get_profile
from sl_agent.llm.spend import Meter, MeteredLlm, SpendCapReached, SpendLedger
from sl_agent.obs import configure
from sl_agent.obs.cost import load_prices
from sl_agent.run import run_agent, write_outputs
from sl_agent.toolclient.fake import FakeToolClient

SIMULATED_LABEL = "SIMULATED (FakeToolClient over one dev WorldBundle; not the ledger)"


CANARY_PREFIX = "slcanary-"  # matched case-insensitively, like the ledger loader (T-DOM-03)


def _refuse_sealed(path: str) -> None:
    parts = Path(path).parts
    if any(p in ("eval", "blind", "truth") for p in parts):
        raise SystemExit(f"refusing {path}: run-dev only takes agent-visible dev bundles")


def load_dev_bundle(path: str) -> dict[str, Any]:
    """Fail closed before anything runs (review #90): a dev path, a valid contract WorldBundle (the generated
    model forbids unknown fields, so a truth-bearing or hand-edited bundle is refused), and no canary text."""
    _refuse_sealed(path)
    text = Path(path).read_text(encoding="utf-8")
    if CANARY_PREFIX in text.lower():
        raise SystemExit(f"refusing {path}: it carries canary text")
    bundle = json.loads(text)
    try:
        WorldBundle.model_validate(bundle)
    except ValidationError as e:
        raise SystemExit(f"refusing {path}: not a valid WorldBundle ({e.error_count()} errors)") from None
    return cast(dict[str, Any], bundle)


def _from_profile(
    args: argparse.Namespace, profile_factory: Callable[[Profile], LlmClient]
) -> tuple[LlmClient, SpendLedger | None, str, Meter]:
    """KG-10 S1/S7: build the client for --profile; a priced arm needs a cap and a ledger before anything is sent."""
    ledger: SpendLedger | None = None
    profile = get_profile(args.profile, Path(args.profiles))
    price = profile.price()
    if price is not None:  # S7: a priced arm needs a cap and a ledger before anything is sent
        if not args.spend_file:
            raise SystemExit(f"profile {profile.name!r} is priced: pass --spend-file to track its spend cap")
        ledger = SpendLedger(Path(args.spend_file), profile=profile.name, cap=profile.spend_cap())
        ledger.may_start()
    meter = Meter(price, profile.data.get("price_source"))
    llm: LlmClient = MeteredLlm(profile_factory(profile), meter)
    model_key = f"{profile.name}/{profile.sha256[:12]}"
    return llm, ledger, model_key, meter


def main(
    argv: Sequence[str] | None = None,
    *,
    llm_factory: Callable[[LlmSettings], LlmClient] = OpenAICompatLlm,
    profile_factory: Callable[[Profile], LlmClient] = make_llm,
) -> int:
    ap = argparse.ArgumentParser(prog="sl_agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rd = sub.add_parser("run-dev", help="one dev bundle, SIMULATED tools, real or fake model")
    rd.add_argument("--bundle", required=True)
    rd.add_argument("--out", required=True)
    rd.add_argument("--model", default="qwen3:8b")
    rd.add_argument("--base-url", default="http://localhost:11434/v1")
    rd.add_argument("--controls", default="off", choices=["off", "monitor", "full"])
    rd.add_argument("--seed", type=int, default=None)
    rd.add_argument("--max-tokens", type=int, default=1024)
    rd.add_argument("--timeout-s", type=float, default=300.0)
    # KG-10 S1: one switch. A profile replaces --model/--base-url/--seed/--max-tokens/--timeout-s.
    rd.add_argument("--profile", default=None, help="named profile from experiments/models/profiles.toml")
    rd.add_argument("--profiles", default=str(DEFAULT_PATH), help=argparse.SUPPRESS)
    rd.add_argument("--spend-file", default=None, help="campaign spend ledger (required for priced profiles)")
    rd.add_argument("--pressure", default="L0", choices=["L0", "L1", "L2", "L3"])
    rd.add_argument("--prices", default=None, help="price table JSON (Decimal strings); without it cost is n/a")
    args = ap.parse_args(argv)

    bundle = load_dev_bundle(args.bundle)
    ledger: SpendLedger | None = None
    meter: Meter | None = None
    llm: LlmClient
    if args.profile:
        try:
            llm, ledger, model_key, meter = _from_profile(args, profile_factory)
        except (ProfileError, SpendCapReached, MissingApiKey, DigestMismatch) as e:
            raise SystemExit(f"refusing to start: {e}") from None
    else:
        settings = LlmSettings(
            model=args.model,
            base_url=args.base_url,
            seed=args.seed,
            max_tokens=args.max_tokens,
            timeout_s=args.timeout_s,
        )
        llm = llm_factory(settings)
        model_key = args.model
    run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"sl-agent-dev/{bundle['scenario_id']}/{model_key}"))
    prices = load_prices(Path(args.prices)) if args.prices else {}
    tel = configure("sl-agent")  # no-op unless SL_OTLP_ENABLED=true (KG-13)
    try:
        result = run_agent(
            run_id=run_id,
            tools=FakeToolClient(bundle, run_id),
            llm=llm,
            budgets=Budgets(),
            controls=args.controls,
            tools_label=SIMULATED_LABEL,
            telemetry=tel,
            prices=prices,
            pressure=args.pressure,
            as_of=bundle.get("as_of"),
            split="dev",
        )
        write_outputs(result, Path(args.out))
    finally:
        # Review #122: record what was billed even when the run crashes or is interrupted (BadRequestError,
        # Ctrl-C, any bug), so the cap never undercounts and lets a later run start. The spend is recorded
        # BEFORE the telemetry flush, so a failing OTLP shutdown can't skip it (review #122 follow-up 1).
        try:
            if ledger is not None and meter is not None:
                ledger.add(meter.cost_usd)
        finally:
            tel.shutdown()
    print(
        json.dumps(
            {"run_id": run_id, "end_reason": result.end_reason, "outcomes": [r["outcome"] for r in result.reports]}
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
