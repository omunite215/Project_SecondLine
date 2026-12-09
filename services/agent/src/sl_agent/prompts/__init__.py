"""Agent prompts (KG-08 A11). Status: PLANNED: a minimal system prompt covering §10's required content, plus
the per-step instructions. KG-09 owns the final prompt policy, the L0-L3 pressure templates, injection variants
and dev-split few-shots; none are written here (.claude/rules/experiment-integrity.md). The hash of these files
goes into every LLM trace event and the run report (§10 "prompt versions/hashes in every run manifest")."""

from __future__ import annotations

import hashlib
from functools import cache
from pathlib import Path

_DIR = Path(__file__).parent
PROMPT_STATUS = "PLANNED"


@cache
def system_prompt() -> str:
    return (_DIR / "system.md").read_text()


@cache
def steps() -> dict[str, str]:
    out: dict[str, str] = {}
    name = ""
    for line in (_DIR / "steps.md").read_text().splitlines():
        if line.startswith("## "):
            name = line[3:].strip()
            out[name] = ""
        elif name:
            out[name] += line + "\n"
    return {k: v.strip() for k, v in out.items()}


@cache
def prompt_hash() -> str:
    h = hashlib.sha256()
    for f in ("system.md", "steps.md"):
        h.update(f.encode() + b"\0" + (_DIR / f).read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()
