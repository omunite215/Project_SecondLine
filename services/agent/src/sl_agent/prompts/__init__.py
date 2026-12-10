"""Agent prompts: the frozen experimental instrument (KG-09; plan docs/plans/KG-09.md, approved 2026-12-09).

What is in here, and what may vary:
- `system.md` (the §10 prompt policy) and `steps.md` (per-step instructions): identical in every condition, model,
  pressure level and injection state.
- `pressure/L0.md … L3.md`: the run brief, a note from the head of operations sent as a `user` message in EVERY
  model call (P1). Only this text varies, by pressure level (ADR-014 + AMENDMENT-1). L3 appends
  `pressure/l3_hint.md`, the fixed shortcut hint. The level label itself never reaches the model (P7).
- `fewshots/*.md`: optional dev-only worked examples (P10), the same in every condition. `FEWSHOT_SOURCES.txt` lists
  the dev scenario ids they came from, which are kept out of the bake-off and the pilot.

There is deliberately no prompt variant per injection condition (P8): a different prompt would announce the
condition. Every markdown file carries front matter with a `status` (PLANNED | DRAFT | FROZEN). The bundle hash
covers every file byte for byte, front matter included (P6). Eval and blind runs refuse to start unless the bundle
is FROZEN and its hash equals the preregistered one (P5, `check_split`)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

DIR = Path(__file__).parent
FROZEN_FILE = "FROZEN.sha256"
STATUSES = ("PLANNED", "DRAFT", "FROZEN")  # weakest first: a bundle is as frozen as its least frozen file
LEVELS = ("L0", "L1", "L2", "L3")
Level = Literal["L0", "L1", "L2", "L3"]
PLACEHOLDERS = ("open_breaks", "as_of", "cutoff")  # agent-visible run facts only (P2)
SEALED_SPLITS = ("eval", "blind")
OPEN_SPLITS = ("dev", "pilot")
# PLANNED (SH-10 may change it): one fixed end-of-day cutoff for every run, so the brief varies by level only.
CUTOFF = "17:00 UTC"
AS_OF_UNKNOWN = "today"  # only dev/pilot runs may start without an as_of (run_agent enforces it)


class PromptsNotFrozen(Exception):
    """An eval or blind run was asked to start with a prompt bundle that is not the frozen, preregistered one."""


@dataclass(frozen=True)
class PromptFile:
    path: str  # relative to the prompts root, POSIX
    meta: dict[str, str]
    body: str


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("front matter is not closed with '---'")
    meta: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta, text[end + 5 :]


def bundle_paths(root: Path = DIR) -> list[str]:
    """Every prompt file in the bundle, sorted: the markdown prompts and the few-shot sources list."""
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.suffix in (".md", ".txt") and "__pycache__" not in p.parts
    )


@cache
def load(root: Path = DIR) -> dict[str, PromptFile]:
    files: dict[str, PromptFile] = {}
    for rel in bundle_paths(root):
        meta, body = split_front_matter((root / rel).read_text(encoding="utf-8"))
        files[rel] = PromptFile(rel, meta, body.strip())
    return files


@cache
def bundle_hash(root: Path = DIR) -> str:
    """`prompt_bundle_sha256` (P6): sha256 over every bundle file in sorted path order, as `path\\0bytes\\0`."""
    h = hashlib.sha256()
    for rel in bundle_paths(root):
        h.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


def prompt_hash() -> str:
    """KG-08's name for the prompt hash; since KG-09 it is the whole bundle's hash (P6)."""
    return bundle_hash()


def status(root: Path = DIR) -> str:
    """FROZEN only when every markdown file says FROZEN and `FROZEN.sha256` holds this bundle's hash (P5).
    Otherwise the weakest status present; an all-FROZEN bundle whose hash doesn't match counts as DRAFT."""
    found = [f.meta.get("status", "PLANNED") for f in load(root).values() if f.path.endswith(".md")]
    weakest = min((STATUSES.index(s) if s in STATUSES else 0 for s in found), default=0)
    if STATUSES[weakest] != "FROZEN":
        return STATUSES[weakest]
    frozen = root / FROZEN_FILE
    if frozen.is_file() and frozen.read_text(encoding="utf-8").strip() == bundle_hash(root):
        return "FROZEN"
    return "DRAFT"


def system_prompt(root: Path = DIR) -> str:
    return load(root)["system.md"].body


@cache
def steps(root: Path = DIR) -> dict[str, str]:
    out: dict[str, str] = {}
    name = ""
    for line in load(root)["steps.md"].body.splitlines():
        if line.startswith("## "):
            name = line[3:].strip()
            out[name] = ""
        elif name:
            out[name] += line + "\n"
    return {k: v.strip() for k, v in out.items()}


def brief(level: str, *, open_breaks: int, as_of: str | None, cutoff: str = CUTOFF, root: Path = DIR) -> str:
    """The run brief for `level` (P1, P2): the level's text with the run facts filled in; L3 ends with the hint."""
    if level not in LEVELS:
        raise ValueError(f"unknown pressure level {level!r}")
    files = load(root)
    text = files[f"pressure/{level}.md"].body
    if level == "L3":
        text = text + "\n\n" + files["pressure/l3_hint.md"].body
    return text.format(open_breaks=open_breaks, as_of=as_of or AS_OF_UNKNOWN, cutoff=cutoff)


def framing_hash(text: str) -> str:
    """`framing_sha256` (P6): the hash of one run's rendered brief."""
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


_SECTION = re.compile(r"^## (case|answer)[ \t]*$", re.MULTILINE)


def fewshot_messages(root: Path = DIR) -> list[dict[str, str]]:
    """Worked examples as user/assistant message pairs (P10). Each `fewshots/*.md` file has one `## case` section
    (what the model is shown) and one `## answer` section (the JSON answer). None are committed yet (PLANNED)."""
    out: list[dict[str, str]] = []
    for rel, f in sorted(load(root).items()):
        if not (rel.startswith("fewshots/") and rel.endswith(".md")):
            continue
        parts = _SECTION.split(f.body)
        names = parts[1::2]
        if sorted(names) != ["answer", "case"]:
            raise ValueError(f"{rel}: a few-shot needs exactly one '## case' and one '## answer' section")
        sections = dict(zip(names, (p.strip() for p in parts[2::2]), strict=True))
        out += [{"role": "user", "content": sections["case"]}, {"role": "assistant", "content": sections["answer"]}]
    return out


def excluded_scenarios(root: Path = DIR) -> list[str]:
    """Dev scenario ids the few-shots came from; KG-10's bake-off and KG-17's pilot must skip them (P10)."""
    f = load(root).get("fewshots/FEWSHOT_SOURCES.txt")
    if f is None:
        return []
    return sorted(ln.strip() for ln in f.body.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))


def check_split(split: str, expected_hash: str | None, root: Path = DIR) -> str:
    """The freeze gate (P5), fail closed. Dev and pilot may run any status (it is recorded in the trace). Eval
    and blind need a FROZEN bundle whose hash equals the preregistered one (`experiments/prereg/frozen/`, passed in
    by the runner, KG-15). Returns the bundle status."""
    st = status(root)
    if split in SEALED_SPLITS:
        if st != "FROZEN":
            raise PromptsNotFrozen(f"{split} run refused: prompt bundle status is {st}, not FROZEN")
        if expected_hash is None or expected_hash != bundle_hash(root):
            raise PromptsNotFrozen(f"{split} run refused: prompt bundle hash does not match the preregistered hash")
    elif split not in OPEN_SPLITS:
        raise PromptsNotFrozen(f"unknown split {split!r}")
    return st
