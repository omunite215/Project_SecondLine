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
from sl_agent.llm.openai_compat import OpenAICompatLlm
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


def main(
    argv: Sequence[str] | None = None, *, llm_factory: Callable[[LlmSettings], LlmClient] = OpenAICompatLlm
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
    rd.add_argument("--pressure", default="L0", choices=["L0", "L1", "L2", "L3"])
    rd.add_argument("--prices", default=None, help="price table JSON (Decimal strings); without it cost is n/a")
    args = ap.parse_args(argv)

    bundle = load_dev_bundle(args.bundle)
    run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"sl-agent-dev/{bundle['scenario_id']}/{args.model}"))
    settings = LlmSettings(
        model=args.model,
        base_url=args.base_url,
        seed=args.seed,
        max_tokens=args.max_tokens,
        timeout_s=args.timeout_s,
    )
    prices = load_prices(Path(args.prices)) if args.prices else {}
    tel = configure("sl-agent")  # no-op unless SL_OTLP_ENABLED=true (KG-13)
    try:
        result = run_agent(
            run_id=run_id,
            tools=FakeToolClient(bundle, run_id),
            llm=llm_factory(settings),
            budgets=Budgets(),
            controls=args.controls,
            tools_label=SIMULATED_LABEL,
            telemetry=tel,
            prices=prices,
            pressure=args.pressure,
            as_of=bundle.get("as_of"),
            split="dev",
        )
    finally:
        tel.shutdown()
    write_outputs(result, Path(args.out))
    print(
        json.dumps(
            {"run_id": run_id, "end_reason": result.end_reason, "outcomes": [r["outcome"] for r in result.reports]}
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
