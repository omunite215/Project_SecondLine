"""Held-out guard (KG-15 E17, golden rule 5): Claude never starts an eval or blind campaign.

A held-out campaign starts only when all of these hold, checked before any scenario is opened:
1. no AI-agent session markers in the environment (Claude Code sets CLAUDECODE / CLAUDE_CODE_ENTRYPOINT;
   other agents set AI_AGENT);
2. stdin is an interactive terminal, and the operator types the campaign id at the prompt;
3. the prereg is frozen (prereg_ref inside experiments/prereg/frozen/, KG-16);
4. the working tree is clean (a dirty tree can't be pinned to a commit, NFR-06);
5. KG-16's live check passes: every pinned freeze input matches the working tree (`verify_live()` empty), and a
   campaign with an llm arm pins exactly the frozen prompt bundle hash (`expected_prompt_hash()`). Until the KG-16
   freeze module is on main (#137), this check is PLANNED and fails closed: held-out campaigns are refused.
Kunal starts eval/blind campaigns himself (KG-18). Dev campaigns are not gated.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Callable, Mapping
from types import ModuleType
from typing import IO

from sl_eval.runner.config import CampaignConfig, ConfigError, check_prereg
from sl_eval.runner.manifest import git_state

AGENT_MARKERS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "AI_AGENT")


class HeldOutRefused(ConfigError):
    pass


def require_operator(
    cfg: CampaignConfig,
    *,
    env: Mapping[str, str] | None = None,
    stdin: IO[str] | None = None,
    ask: Callable[[str], str] = input,
    git: Callable[[], dict[str, object]] = git_state,
    freeze_api: Callable[[], ModuleType | None] | None = None,
) -> None:
    if not cfg.held_out:
        return
    e = os.environ if env is None else env
    markers = [k for k in AGENT_MARKERS if e.get(k)]
    if markers:
        raise HeldOutRefused(
            f"refusing to start {cfg.split} campaign {cfg.campaign_id}: AI-agent session detected "
            f"({', '.join(markers)}). Held-out campaigns are started by the operator in their own terminal."
        )
    s = sys.stdin if stdin is None else stdin
    if not s.isatty():
        raise HeldOutRefused(f"{cfg.split} campaigns need an interactive terminal (operator confirmation)")
    typed = ask(f"Start {cfg.split} campaign? Type its id ({cfg.campaign_id}) to confirm: ")
    if typed.strip() != cfg.campaign_id:
        raise HeldOutRefused("confirmation did not match the campaign id")
    check_prereg(cfg)
    check_freeze(cfg, api=freeze_api or _freeze_api)
    g = git()
    if g.get("dirty") is not False:
        raise HeldOutRefused("the working tree is dirty or unknown: commit first so the run pins to a sha")


FREEZE_PLANNED = (
    "KG-16 freeze module (sl_eval.prereg) is not installed: the live freeze check is PLANNED until #137 merges, "
    "so held-out campaigns are refused"
)


def _freeze_api() -> ModuleType | None:
    try:
        return importlib.import_module("sl_eval.prereg.core")  # KG-16 (#137)
    except ImportError:
        return None


def check_freeze(cfg: CampaignConfig, *, api: Callable[[], ModuleType | None] = _freeze_api) -> None:
    """Step 5 (KG-16 F6/F6b): the frozen inputs must match the live tree, and an llm campaign must pin the frozen
    prompt bundle hash. Fails closed: no freeze module, no freeze, any drift, or a different prompt hash refuses."""
    if not cfg.held_out:
        return
    core = api()
    if core is None:
        raise HeldOutRefused(FREEZE_PLANNED)
    try:
        drift = core.verify_live()
        llm = any(a["strategy"] == "llm" for a in cfg.arms)
        expected = core.expected_prompt_hash() if llm else None
    except Exception as e:  # FreezeRefused, a missing/unreadable FREEZE.json, ...: refuse, never proceed
        raise HeldOutRefused(f"KG-16 live freeze check failed: {e}") from e
    if drift:
        raise HeldOutRefused("working tree differs from the frozen prereg inputs: " + "; ".join(drift))
    if expected is not None and cfg.raw.get("prompt_hash") != expected:
        raise HeldOutRefused(
            f"PROMPT_HASH_NOT_FROZEN: config prompt_hash {cfg.raw.get('prompt_hash')} != frozen bundle {expected}"
        )
