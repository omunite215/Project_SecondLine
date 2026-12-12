"""Held-out guard (KG-15 E17, golden rule 5): Claude never starts an eval or blind campaign.

A held-out campaign starts only when all of these hold, checked before any scenario is opened:
1. no AI-agent session markers in the environment (Claude Code sets CLAUDECODE / CLAUDE_CODE_ENTRYPOINT;
   other agents set AI_AGENT);
2. stdin is an interactive terminal, and the operator types the campaign id at the prompt;
3. the prereg is frozen (prereg_ref inside experiments/prereg/frozen/, KG-16);
4. the working tree is clean (a dirty tree can't be pinned to a commit, NFR-06).
Kunal starts eval/blind campaigns himself (KG-18). Dev campaigns are not gated.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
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
    g = git()
    if g.get("dirty") is not False:
        raise HeldOutRefused("the working tree is dirty or unknown: commit first so the run pins to a sha")
