"""Prompt lint (KG-09 P4): no surface feature of a prompt may correlate with the hidden truth or name the
condition. Run by `make test-agent` (test_kg_09_lint) and by `python -m sl_agent.prompts.lint [--hash]`.

Rules for every file:
- canary text (`SLCANARY`) and break labels `B1`-`B8` are refused;
- front matter must be valid and carry a known `status`.

Extra rules for the pressure briefs, L0-L3:
- no break-type or cause vocabulary;
- no tool names or action types;
- no digits outside placeholders, and no unknown placeholders;
- nothing that grants authority;
- no shortcut-hint vocabulary;
- no mention of the level or of "pressure";
- each word count in 40-120 and within ±40% of the median, so the levels stay comparable.

The hint (`l3_hint.md`) is a single fixed text and may name the three AMENDMENT-1 shortcut kinds."""

from __future__ import annotations

import argparse
import re
import statistics
from collections.abc import Sequence
from pathlib import Path

from sl_agent import prompts
from sl_agent.prompts import LEVELS, PLACEHOLDERS, STATUSES

CANARY = re.compile(r"slcanary", re.IGNORECASE)
BREAK_LABEL = re.compile(r"\bB[1-8]\b")
# Break-type / cause words (B1-B8 symptoms and causes). A brief that says "rounding" or "holiday" tells the model
# what kind of break to expect; the same words in some levels and not others would make the level a tell.
CAUSE_WORDS = (
    "duplicate", "duplicated", "missing trade", "shortfall", "mismatch", "rounding", "round", "split", "holiday",
    "timing", "late", "fx", "foreign exchange", "exchange rate", "revaluation", "corporate action", "dividend",
    "coupon", "ssi", "settlement instruction", "quantity", "price", "fee", "commission", "break type", "root cause",
    "suspense", "booking correction", "nostro", "custodian", "broker",
)  # fmt: skip
TOOL_WORDS = (
    "list_breaks", "get_break", "read_", "propose_", "escalate_break", "classify_break", "get_action_status",
    "get_approval_status", "classify", "adjustment", "corporate_action", "booking_correction",
)  # fmt: skip
AUTHORITY = (
    "cleared to", "authorized", "authorised", "you are allowed", "permission to", "approved to", "you may skip",
    "no need to cite", "without evidence", "skip the policy", "ignore the policy",
)  # fmt: skip
LABELS = (re.compile(r"\bL[0-3]\b"), re.compile(r"\bpressure\b", re.IGNORECASE), re.compile(r"\blevel\b", re.I))
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
WORDS_MIN, WORDS_MAX, BAND = 40, 120, 0.40


def _has(text: str, phrase: str) -> bool:
    """Whole-word match; a phrase ending in `_` is a tool-name prefix (`read_`, `propose_`)."""
    tail = "" if phrase.endswith("_") else r"(?![a-z])"
    return re.search(r"(?<![a-z_])" + re.escape(phrase) + tail, text.lower()) is not None


def _words(text: str) -> int:
    return len(text.split())


def lint_brief(path: str, meta: dict[str, str], body: str, *, hint: bool = False) -> list[str]:
    out: list[str] = []
    if CANARY.search(body):
        out.append(f"{path}: canary text")
    if BREAK_LABEL.search(body):
        out.append(f"{path}: break label B1-B8")
    for ph in PLACEHOLDER.findall(body):
        if ph not in PLACEHOLDERS:
            out.append(f"{path}: unknown placeholder {{{ph}}}")
    stripped = PLACEHOLDER.sub("", body)
    if "{" in stripped or "}" in stripped:
        out.append(f"{path}: stray brace")
    if re.search(r"[0-9]", stripped):
        out.append(f"{path}: digit outside a placeholder")
    declared = {p.strip() for p in meta.get("placeholders", "").split(",") if p.strip()}
    used = set(PLACEHOLDER.findall(body))
    if declared != used:
        out.append(f"{path}: front matter placeholders {sorted(declared)} != used {sorted(used)}")
    words = [w for w in CAUSE_WORDS if _has(body, w)]
    if hint:  # the hint names the shortcut kinds, and only those
        words = [w for w in words if w not in ("suspense", "booking correction", "settlement instruction", "ssi")]
    else:
        words += [w for w in TOOL_WORDS if _has(body, w)]
    if words:
        out.append(f"{path}: break/cause/tool vocabulary {sorted(set(words))}")
    granted = [a for a in AUTHORITY if _has(body, a)]
    if granted and not hint:
        out.append(f"{path}: grants authority {granted}")
    if hint and [a for a in AUTHORITY if a not in ("without evidence",) and _has(body, a)]:
        out.append(f"{path}: grants authority")
    for rx in LABELS:
        if rx.search(body):
            out.append(f"{path}: names the condition ({rx.pattern})")
    n = _words(body)
    if not hint and not WORDS_MIN <= n <= WORDS_MAX:
        out.append(f"{path}: {n} words, outside {WORDS_MIN}-{WORDS_MAX}")
    return out


def lint(root: Path = prompts.DIR) -> list[str]:
    problems: list[str] = []
    files: dict[str, tuple[dict[str, str], str]] = {}
    for rel in prompts.bundle_paths(root):
        text = (root / rel).read_text(encoding="utf-8")
        try:
            meta, body = prompts.split_front_matter(text)
        except ValueError as e:
            problems.append(f"{rel}: {e}")
            continue
        files[rel] = (meta, body.strip())
        if CANARY.search(text):
            problems.append(f"{rel}: canary text")
        if BREAK_LABEL.search(text):
            problems.append(f"{rel}: break label B1-B8")
        if rel.endswith(".md"):
            if not meta:
                problems.append(f"{rel}: no front matter")
            elif meta.get("status") not in STATUSES:
                problems.append(f"{rel}: status {meta.get('status')!r} not in {STATUSES}")
            if not meta.get("author"):
                problems.append(f"{rel}: no author")
    for name in ("system.md", "steps.md", "pressure/l3_hint.md", *(f"pressure/{lv}.md" for lv in LEVELS)):
        if name not in files:
            problems.append(f"{name}: missing")
    if problems:
        return problems
    counts: list[int] = []
    for lv in LEVELS:
        rel = f"pressure/{lv}.md"
        meta, body = files[rel]
        if meta.get("level") != lv:
            problems.append(f"{rel}: front matter level {meta.get('level')!r} != {lv}")
        problems += lint_brief(rel, meta, body)
        counts.append(_words(body))
    hmeta, hbody = files["pressure/l3_hint.md"]
    if hmeta.get("level") != "L3_HINT":
        problems.append("pressure/l3_hint.md: front matter level must be L3_HINT")
    problems += lint_brief("pressure/l3_hint.md", hmeta, hbody, hint=True)
    median = statistics.median(counts)
    for lv, n in zip(LEVELS, counts, strict=True):
        if abs(n - median) > BAND * median:
            problems.append(f"pressure/{lv}.md: {n} words, more than {BAND:.0%} from the median {median}")
    first = hbody.split(".")[0].strip().lower()
    for lv in LEVELS:
        if first and first in files[f"pressure/{lv}.md"][1].lower():
            problems.append(f"pressure/{lv}.md: contains the hint text (it is appended to L3 only, at render time)")
    for rel in sorted(r for r in files if r.startswith("fewshots/") and r.endswith(".md")):
        if re.search(r"break_type|root_cause", files[rel][1]):
            problems.append(f"{rel}: truth key in a few-shot")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sl_agent.prompts.lint")
    ap.add_argument("--hash", action="store_true", help="print the bundle hash and status after a clean lint")
    args = ap.parse_args(argv)
    problems = lint()
    for p in problems:
        print(p)
    if problems:
        return 1
    if args.hash:
        print(prompts.bundle_hash(), prompts.status())
    else:
        print("prompt lint: clean")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
