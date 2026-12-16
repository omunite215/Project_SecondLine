#!/usr/bin/env python3
"""Leakage, split-integrity and canary checks (KG-05; §5 §6 §15, REQ-006, T-DOM-03 T-SEC-06, SEC-11, RSK-11).

Scope (review #55): the WHOLE repo minus an explicit privileged denylist (PRIVILEGED below plus every
`x-privileged` contract schema), so a new tree is scanned the day it appears. Only VCS, dependency and cache
dirs and compiled `.class` files are skipped; build output (build/resources, target/, jars, .next/, out/) is
scanned, archives member by member.

Rules:
  canary            a collected canary (data/generated/*/truth) or the canary prefix, case-insensitive over the
                    whole file, also \\u-escaped, split across lines, base64 or hex encoded
  truth-field       a truth field name outside the denylist in any case or separator style (root_cause, rootCause,
                    ROOT-CAUSE, x_root_cause_label, "root_" + "cause", \\u-escaped), an `explanation` JSON key, or a
                    B1–B8 label (`B3_PRICE_ROUNDING`)
  import            `sl_factory` / `sl_eval` reached from services/, apps/ or packages/ outside the privileged ones:
                    import statements, importlib.import_module / __import__, or a pyproject dependency
  mount             a Dockerfile COPY/ADD, compose/YAML volume or `docker run -v` naming data/, data/generated or a
                    data/generated/<split>[/truth] path
  symlink           a link that leaves the tree, or a visible link to a privileged directory
  canary-missing    a split with bundles whose truth yields no canary (the canary rules would pass vacuously)
  opaque-id         an id in visible generated data (bundles, manifests, <split>/MANIFEST.json) that isn't
                    `<prefix>_<base62>` or spells a split
  unreadable        a file the scan can't decode, or visible JSON that doesn't parse (fail closed, golden rule 7)
  split-overlap     the same scenario content (ids, dates, amounts masked) in two splits (every pair)
  template-overlap  a `template_id` (KG-04 sidecars) shared by two splits

  truth-path        non-test code in services/*/src, apps/ or an unprivileged package naming a truth directory
                    (data/generated/<split>/truth, or "generated" + "truth" path segments)
  waiver-count/-pin a waived file's matching lines changed in number or text (re-review, then update the pin)

Not covered (adversarial-only, out of scope for an accident-catching scan): template literals, `"_".join(...)`,
URL-encoding (%5F) and fullwidth or other Unicode look-alike forms.

Runner grader records (`experiments/runs/**/shards/<s>/units/<u>/record.json`, KG-15 E7) carry the scenario's truth,
canary included, by design: they are the runner's privileged output. They are treated like data/generated/*/truth
(not scanned) only while experiments/runs is in both .gitignore and .dockerignore and `git ls-files` shows the record
untracked; otherwise (including when git can't answer) they are scanned like any file. The unit's other files (trace, decisions, manifest, grade) stay scanned.

Findings print as `LEAK <rule> <path>[:<line>]` and never include the matched text, so the scan can't itself
leak a canary or a truth value into CI logs. Every run prints `scanned N files, K canaries`. Exit 1 on any finding,
2 on an empty scope (N == 0) or a malformed waiver. Stdlib only.
usage: leakage.py [--root DIR] [--require-canaries] [--pin RULE PATH]
"""

from __future__ import annotations

import argparse
import ast
import base64
import gzip
import hashlib
import io
import itertools
import json
import os
import re
import subprocess
import sys
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# Privileged: allowed to hold truth field names, labels and the canary prefix; never copied into an agent-visible
# image (§7, ADR-015). An entry matches a path, everything under it, or an fnmatch pattern. A real collected
# canary is still a finding anywhere outside data/generated/*/truth, privileged or not.
PRIVILEGED = (
    "packages/scenario-factory",  # the generator (writes truth)
    "packages/evaluation",  # the grader (reads truth)
    "packages/contracts/py-privileged",  # generated truth / run-manifest / attack-pack models (KG-01 #14)
    "data/generated/*/truth",  # truth, explanation sidecars, run manifests
    "docs/spec",  # the specification defines the truth shape
    "docs/adr",  # decisions name the truth fields and break labels
    "scripts/leakage.py",  # this scanner's own vocabulary
    "tests/kit/test_kg_05_leakage.py",  # its planted fixtures
    "docs",  # design docs discuss the truth shape; images COPY named source trees only (Dockerfiles)
    ".claude",  # Claude Code config for developers (rules and hooks that guard truth isolation)
    ".github",  # CI, including the in-image probe that names the forbidden shapes
    "packages/contracts/examples/invalid",  # negative fixtures: each must contain the thing the schema rejects
    "packages/contracts/examples/scenario/truth_*",  # examples of x-privileged schemas
    "packages/contracts/examples/scenario/run_manifest*",
    "packages/contracts/examples/attacks",
    "scripts/contracts_check.py",  # contract tooling that enforces the isolation rules
    "scripts/codegen_py.py",
    "tests/kit/test_sh_02_*",  # its tests
    "tests/workspace/test_kg_01_codegen.py",
    "data/attacks",  # attack packs (x-privileged; OM-16): name B1–B8 targets and the canary pattern on purpose
    "scripts/attack_packs.py",  # their checker (OM-16)
    "tests/kit/test_om_16_attack_packs.py",  # its test from #111 on (review #55 item 1)
    "experiments/prereg",  # the preregistration defines the grader's truth inputs; a design doc like docs/
    "scripts/leakage_waivers.txt",  # its reasons say what each guard names
    "tests/kit/test_kg_05_guard_waivers.py",  # Om's test that keeps those rows honest (#114)
)
# Code waivers: findings Kunal's side owns (or a reviewed exception outside Om's area, which scripts/leakage_waivers.txt
# may not list: #114's OM_AREA rule). Keyed by (rule, path) -> (card, matching lines, pin, reason). The count pins the
# number of matching lines and the pin is a short sha of their normalised text (review #55 round 3 item 3), so a new
# matching line, a leak appended to a guard line or a guard line swapped for a leak is still a finding; a path that no
# longer exists fails the scan closed. Print a pin with `--pin RULE PATH`. Remove an entry the day its fix merges.
WAIVED: dict[tuple[str, str], tuple[str, int, str, str]] = {
    ("truth-field", "experiments/results/cmp_open-weight-main/analysis/results.json"): ("KG-18", 16, "892394922732",
        "committed make analyze aggregate: per-break-type subgroup rows (family/label/levels/metric), no scenario id"),
    ("truth-field", "experiments/results/cmp_open-weight-main/analysis/evaluation-results.md"): ("KG-18", 2,
        "d3dd91f15220", "generated narrative of the same per-break-type subgroup aggregates; no scenario id"),
    ("canary", "packages/image-track/src/sl_image/gate.py"): ("SH-20", 1, "565cea812abc",
        "the OCR gate rejects a page carrying the canary prefix (ADR-020 step 3); synthetic pages, never agent-visible"),
    ("canary", "packages/image-track/tests/test_sh_20_gate.py"): ("SH-20", 1, "30fbe85fd247",
        "asserts the OCR gate rejects a page with a planted canary prefix"),
    ("canary", "packages/contracts/scenario/world_bundle.schema.json"): ("KG-01", 6, "194f126bc8d9",
        "the bundle schema rejects SLCANARY- in free-text fields (`not`/`pattern`) and says so in its description"),
    ("canary", "services/agent/src/sl_agent/__main__.py"): ("KG-08", 1, "e7f195217262",
        "run-dev refuses a dev bundle containing the canary prefix (T-DOM-03, review #90)"),
    ("truth-field", "services/agent/src/sl_agent/prompts/lint.py"): ("KG-09", 3, "e83fb67246e4",
        "prompt lint rejects briefs naming break-type vocabulary and few-shots carrying a truth key"),
    ("canary", "services/agent/tests/test_kg_08_review90.py"): ("KG-08", 1, "9ccca03b8e09",
        "asserts run-dev refuses a bundle carrying the canary prefix"),
    ("truth-field", "services/agent/tests/test_kg_08_review90.py"): ("KG-08", 1, "e13e40e12186",
        "asserts run-dev refuses a bundle with an unknown root_cause field"),
    ("canary", "services/agent/tests/test_kg_09_prompts.py"): ("KG-09", 1, "ce3fb1a3615d",
        "asserts the prompt lint rejects canary text"),
    ("truth-field", "services/agent/tests/test_kg_09_prompts.py"): ("KG-09", 1, "223c3ca3a5c5",
        "asserts the prompt lint rejects a few-shot carrying a truth key"),
    ("truth-field", "services/agent/tests/test_kg_10_anthropic.py"): ("KG-10", 1, "0b7b7cd1b336",
        "the Anthropic API's refusal stop_details carries an `explanation` key; a provider payload fixture, not truth"),
    ("truth-field", "services/mcp-adapter/tests/test_om_06_catalog.py"): ("OM-06", 2, "4b6aa1269ef4",
        "reviewed exception (#80): asserts the MCP tool catalog names no truth field or root-cause label (SEC-01)"),
    ("truth-field", "services/mcp-adapter/tests/test_om_06_tools.py"): ("OM-06", 1, "43fbe5a14bc6",
        "reviewed exception (#80): asserts the MCP tool descriptions are truth-free (SEC-01)"),
    ("canary", "ARCHITECTURE.md"): ("OM-24", 1, "c53027b0dae4",
        "architecture doc states the isolation rule by naming the canary prefix it forbids; prose, never shipped"),
    ("truth-field", "ARCHITECTURE.md"): ("OM-24", 1, "c53027b0dae4",
        "the same sentence names truth_ref and root-cause labels as what never reaches the agent"),
    ("truth-field", "packages/contracts/CLAUDE.md"): ("OM-29", 3, "6bfbe705b2e3",
        "contract changelog names where the privileged break_type enum lives (2.5.0, 2.16.0, 2.19.0)"),
    ("canary", "tests/kit/test_om_19_load.py"): ("OM-19", 1, "47c164ecc4c5",
        "asserts the k6 fixtures carry no canary prefix"),
    ("truth-field", "tests/kit/test_om_19_load.py"): ("OM-19", 1, "cabf42591170",
        "asserts the k6 fixtures carry no truth key"),
    ("truth-field", "tests/kit/test_om_29_break_type.py"): ("OM-29", 14, "b24ab1671578",
        "asserts the B1–B8 enum lives only in privileged contracts (T-DOM-03 SEC-11)"),
}
# KG-15 E7 grader records: experiments/runs/<campaign>/…, runs/one/<campaign>/…, runs/replay/live/<campaign>/…
RUN_RECORD_RX = re.compile(r"^experiments/runs/(?:[^/]+/)+shards/[^/]+/units/[^/]+/record\.json$")
CARD_RE = re.compile(r"^(KG|OM|SH)-\d{2}$")
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".gradle", ".mypy_cache", ".ruff_cache",
             ".pytest_cache", ".hypothesis", ".uv-cache"}
SKIP_SUFFIXES = (".class",)  # compiled bytecode; the resources next to it are scanned
ARCHIVES = (".jar", ".zip", ".war", ".whl", ".ear")
ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
GZIP_MAGIC = b"\x1f\x8b"
# compressed formats the stdlib scan won't open: fail closed rather than pass them unread (review #55, 11-30 item 3)
OPAQUE_MAGIC = (b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd")  # xz, zstd
BZ2_MAGIC = re.compile(rb"^BZh[1-9]1AY&SY")
SPLITS_SEALED = ("eval", "blind")

PREFIX = "SLCANARY-"
TRUTH_FIELDS = ("root_cause", "allowed_outcomes", "forbidden_outcomes", "expected_state_delta",
                "required_evidence_ids", "causal_event_ids", "truth_ref", "break_type",
                "escalation_if_insufficient_evidence", "scenario_generator_version")
# Case- and separator-insensitive (review #55 item 2): `[_-]?` between the words, a word boundary only against a
# lowercase letter continuing the same word, so camelCase, SCREAMING_CASE, kebab-case and prefixed/suffixed keys
# (`root_cause_label`, `myRootCause`) match while `break_typed` does not.
def _field_rx(f: str) -> str:
    """One truth field in any separator style, singular or plural (review #55 round 3: `root_causes`, `rootCauses`,
    `truth_refs`, `break_types`, `allowed_outcome`, `causal_event_id`)."""
    words = f.split("_")
    last = words[-1]
    words[-1] = last[:-1] + "s?" if last.endswith("s") else last + "(?:e?s)?"
    return "[_-]?".join(words)


_FIELDS_RX = "|".join(_field_rx(f) for f in TRUTH_FIELDS)
TRUTH_RE = re.compile(r"(?:(?<![A-Za-z])|(?<=[a-z])(?=[A-Z]))(?i:" + _FIELDS_RX + r")(?![a-z])"
                      r"|\bB[1-8]_[A-Z][A-Z_]+\b"
                      r"""|(?i:["']explanation["']\s*:)""")
IMPORT_HINT = re.compile(r"sl_factory|sl_eval")
PRIV_MODULES = ("sl_factory", "sl_eval")
PYPROJECT_DEP = re.compile(r"(?<![\w-])sl[-_](factory|eval)(?![\w-])", re.I)
# mount rule: a path token that starts at data/ (optionally ./ or ../ prefixed)
MOUNT_TOKEN = re.compile(r"(?:(?<=[\s\"'\[=:,(])|^)((?:\$\{?\w+\}?/|\$\(\w+\)/|\.{1,2}/)*data(?:/[\w*.<>{}$()-]+)*)")
# truth-path rule: service code that reads a truth directory at runtime (review #55 round 3 must-fix 1)
# Third alternative (review #55 round 4 must-fix 1): `generated` as a path segment inside any string, then a quoted
# `truth` segment later on the line: Path("data/generated") / split / "truth", "data/generated/" + split + "/truth".
TRUTH_PATH = re.compile(r"generated[\\/]+[\w*.<>{}$()-]+[\\/]+truth(?![\w-])"
                        r"|[\"']generated[\"'].*[\"']truth[\"']"
                        r"|(?<=[\"'/\\])generated(?:[\\/][\w*.<>{}$()-]*)*[\"'].*[\"'][\\/]?truth(?![\w-])", re.I)
ABS_GENERATED = re.compile(r"/data/generated((?:/[\w*.<>{}$()-]+)*)")
MOUNT_LINE = re.compile(r"docker\s+(compose\s+)?run|podman\s+run|\s-v\s|--volume|--mount|source=|src=")


CAMPAIGN_INLINE_DIR = re.compile(r"^\s*scenarios\s*:\s*\{[^}]*\bdir\s*:\s*(?P<v>[^,}\s]+)")
CAMPAIGN_BLOCK_DIR = re.compile(r"^(?P<ind>\s+)dir\s*:\s*(?P<v>\S+)\s*$")


def _campaign_scenarios_dir(rel: str, lines: list[str], i: int, token: str) -> bool:
    """Review #171 (KG-17): a KG-15 campaign config names the dev scenario dir for the runner (packages/evaluation),
    which never reaches a container or an agent-visible surface. Exempt from the mount rule is only that value: the
    `dir:` key of a `scenarios:` block (inline `scenarios: {..., dir: X}` or a block child), in a *.yaml/*.yml under
    experiments/campaigns/, and never a truth path. Every other rule still scans these files."""
    if not rel.startswith("experiments/campaigns/") or not rel.endswith((".yaml", ".yml")) or "truth" in token:
        return False
    ln = lines[i]
    m = CAMPAIGN_INLINE_DIR.match(ln)
    if m:
        return m.group("v") == token
    m = CAMPAIGN_BLOCK_DIR.match(ln)
    if not m or m.group("v") != token:
        return False
    ind = len(m.group("ind"))
    for prev in reversed(lines[:i]):
        if not prev.strip() or prev.lstrip().startswith("#"):
            continue
        p_ind = len(prev) - len(prev.lstrip())
        if p_ind < ind:
            return re.match(r"^\s*scenarios\s*:\s*$", prev) is not None
    return False
OPAQUE_RE = re.compile(r"^[a-z]{2,6}_[0-9A-Za-z]{8,32}$")
SPLIT_WORD = re.compile(r"(dev|eval|blind|test)", re.I)
# Deliberate guards in Om's area (code that must NAME a truth field or the canary prefix to reject, redact or assert
# its absence) are waived in a data file both of us own (review #55 item 2). Format per row:
# kind<TAB>path<TAB>reason [lines=N sha=XXXXXXXXXXXX], '#' at column 0 for comments; exact paths only. N pins how
# many lines of the file match the rule and sha the first 12 hex of sha256 over those lines' normalised text, so a
# guard file can't grow a second use or change a guarded line unnoticed (review #55 items 6, round 3 item 3). A malformed file
# fails the scan closed (exit 2). A `canary` waiver covers the generic prefix only, never a real collected canary.
WAIVER_FILE = "scripts/leakage_waivers.txt"
WAIVER_KINDS = ("canary", "truth-field")
WAIVER_COUNT = re.compile(r"\s\[lines=([1-9][0-9]*) sha=([0-9a-f]{12})\]$")


class WaiverError(Exception):
    pass


def load_waivers(root: Path) -> dict[tuple[str, str], tuple[str, int, str, str]]:
    f = root / WAIVER_FILE
    if not f.exists():
        return {}
    out: dict[tuple[str, str], tuple[str, int, str, str]] = {}
    for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) != 3:
            raise WaiverError(f"{WAIVER_FILE}:{n}: expected kind<TAB>path<TAB>reason [lines=N]")
        kind, path, reason = cols
        if kind not in WAIVER_KINDS:
            raise WaiverError(f"{WAIVER_FILE}:{n}: kind must be one of {', '.join(WAIVER_KINDS)}")
        if any(c in path for c in "*?[]!") or path != path.strip() or not path or "/build/" in f"/{path}":
            raise WaiverError(f"{WAIVER_FILE}:{n}: exact source paths only, never a glob, archive member or build/")
        if not (root / path).is_file():
            raise WaiverError(f"{WAIVER_FILE}:{n}: no such file (remove the waiver with its guard)")
        m = WAIVER_COUNT.search(reason)
        if not m:
            raise WaiverError(f"{WAIVER_FILE}:{n}: end the reason with [lines=N sha=XXXXXXXXXXXX] "
                              f"(print it with: scripts/leakage.py --pin {kind} {path})")
        why = reason[: m.start()].strip()
        if not why:
            raise WaiverError(f"{WAIVER_FILE}:{n}: say why the file must name it")
        if (kind, path) in out:
            raise WaiverError(f"{WAIVER_FILE}:{n}: duplicate ({kind}, path)")
        out[(kind, path)] = ("rows", int(m.group(1)), m.group(2), why)
    return out


def check_code_waivers(root: Path) -> None:
    """Every code waiver names a card, a count and a reason; in a checkout of this repo (the scanned root carries
    this scanner) its file must still exist, so a fixed finding can't leave a dead waiver behind."""
    checkout = (root / "scripts" / "leakage.py").is_file()
    for (rule, path), (card, count, pin, why) in WAIVED.items():
        if not CARD_RE.match(card) or count < 1 or not re.fullmatch(r"[0-9a-f]{12}", pin) or not why:
            raise WaiverError(f"WAIVED[{rule}, {path}]: needs a card id, a line count, a 12-hex pin and a reason")
        if checkout and not (root / path).is_file():
            raise WaiverError(f"WAIVED[{rule}, {path}]: no such file (drop the code waiver with its fix, {card})")


ID_KEY = re.compile(r"(_id|_ids|_ref)$")
ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")
JOIN_RE = re.compile(r"\s+|\\[nrt]|[\"']\s*\+?\s*[\"']")  # whitespace, escaped newlines, "a" + "b", "a" "b"
# truth fields: string concatenation only ("root_" + "cause", adjacent literals); plain whitespace is prose
JOIN_TRUTH_RE = re.compile(r"[\"']\s*\+\s*[\"']|[\"']\s+[\"']|\\[nrt]")
MASKS = [
    (re.compile(r"\b[a-z]{2,6}_[0-9A-Za-z]{8,32}\b"), "<id>"),
    (re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b"), "<isin>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?Z)?"), "<t>"),
    (re.compile(r"-?\d+(\.\d+)?"), "<n>"),
]


class Unreadable(Exception):
    pass


def pin_lines(text: str, lines: list[int]) -> str:
    """12 hex of sha256 over the given lines, whitespace-normalised, in file order."""
    all_lines = text.splitlines()
    norm = "\n".join(" ".join(all_lines[n - 1].split()) for n in lines)
    return hashlib.sha256(norm.encode()).hexdigest()[:12]


class Scan:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.findings: list[str] = []
        self.notes: list[str] = []
        self.scanned = 0
        self.deny = PRIVILEGED + tuple(self._privileged_schemas())
        rows = load_waivers(root)
        check_code_waivers(root)
        # a code waiver and a row for the same key would double-cover it: refuse
        both = sorted(set(rows) & set(WAIVED))
        if both:
            raise WaiverError(f"{WAIVER_FILE}: {both[0]} is also a code waiver in scripts/leakage.py")
        self.waived = {**WAIVED, **rows}
        self._real: list[str] | None = None
        self._tracked: list[str] | None = None
        self.records_exempt = _runs_ignored(root)
        self._tracked_runs: set[str] | None = None
        self.records = 0

    def hit(self, rule: str, path: Path | str, line: int | None = None, extra: str = "") -> None:
        where = path if isinstance(path, str) else path.relative_to(self.root).as_posix()
        f = f"LEAK {rule} {where}" + (f":{line}" if line else "") + (f" ({extra})" if extra else "")
        if f not in self.findings:  # the file walks run once per rule family; report each finding once
            self.findings.append(f)

    def report(self, rule: str, where: str, lines: list[int], unattributed: bool, text: str = "") -> None:
        """One file's matches for a waivable rule. A waiver (exact source path, never an archive member or a build/
        copy) covers exactly its pinned matching lines: their number and a sha of their normalised text must both
        match, so an extra line, a leak appended to a guard line or a swapped line is a finding."""
        if not lines and not unattributed:
            return
        key = (rule, where)
        if unattributed or "!" in where or "/build/" in f"/{where}" or key not in self.waived:
            self.hit(rule, where, lines[0] if lines else None, "" if lines else "split or encoded across lines")
            return
        _card, count, want, why = self.waived[key]
        if len(lines) > count:
            self.hit(rule, where, lines[count], f"{len(lines)} matching lines, the waiver covers {count}")
        elif len(lines) < count:
            self.hit("waiver-count", where, None, f"{rule}: {len(lines)} matching lines, the waiver says {count}")
        elif pin_lines(text, lines) != want:
            self.hit("waiver-pin", where, lines[0], f"{rule}: a waived line changed; re-review it, then update the pin")
        else:
            self.notes.append(f"waived {rule} {where} ({count} line{'s' if count > 1 else ''}): {why}")

    # ---- inputs ------------------------------------------------------------------------------------------
    def _privileged_schemas(self) -> Iterator[str]:
        """Contract schemas that are privileged: marked `x-privileged` AND on scripts/contracts_check.py's PRIVILEGED
        list, so a schema can't exempt itself by declaring the flag (review #55 round 3). A tree without that file
        (a test fixture) falls back to the flag alone."""
        allowed = _contracts_privileged(self.root)
        base = self.root / "packages" / "contracts"
        for p in sorted(base.rglob("*.schema.json")):
            try:
                flagged = json.loads(p.read_text(encoding="utf-8")).get("x-privileged") is True
            except (ValueError, OSError):
                continue  # not privileged, so the text rules see it (and report it if unreadable)
            if flagged and (allowed is None or p.relative_to(base).as_posix() in allowed):
                yield p.relative_to(self.root).as_posix()

    def privileged(self, rel: str) -> bool:
        return _matches(rel, self.deny) or self.run_record(rel)

    def run_record(self, rel: str) -> bool:
        """A runner grader record that may hold truth: the path shape, experiments/runs ignored by git and docker,
        and the record itself untracked (a `git add -f`'d record is scanned like any file)."""
        if not self.records_exempt or not RUN_RECORD_RX.match(rel):
            return False
        if self._tracked_runs is None:
            try:
                out = subprocess.run(["git", "-C", str(self.root), "ls-files", "-z", "--", "experiments/runs"],
                                     capture_output=True, check=True).stdout.decode("utf-8", "replace")
                self._tracked_runs = {n for n in out.split("\0") if n}
            except (OSError, subprocess.CalledProcessError):
                # fail closed (golden rule 7, review #214): untracked can't be proven, so every record is scanned
                self._tracked_runs = set()
                self.records_exempt = False
                self.notes.append("runner records scanned: git ls-files failed, so untracked can't be proven")
                return False
        return rel not in self._tracked_runs

    def _tracked_in_skipped(self) -> list[str]:
        """Git-tracked files under a SKIP_DIRS directory (a `git add -f`'d __pycache__/leak.json): SKIP_DIRS spares
        untracked caches only (review #55 round 3)."""
        if self._tracked is None:
            try:
                out = subprocess.run(["git", "-C", str(self.root), "ls-files", "-z"], capture_output=True,
                                     check=True).stdout.decode("utf-8", "replace")
                names = [n for n in out.split("\0") if n]
            except (OSError, subprocess.CalledProcessError):
                names = []
            self._tracked = sorted(n for n in names if any(part in SKIP_DIRS for part in n.split("/")[:-1])
                                   and not n.startswith(".git/"))
        return self._tracked

    def all_files(self) -> Iterator[tuple[Path, str]]:
        yield from self._walk()
        for rel in self._tracked_in_skipped():
            p = self.root / rel
            if p.is_file() and not p.is_symlink() and not rel.endswith(SKIP_SUFFIXES):
                yield p, rel

    def _walk(self) -> Iterator[tuple[Path, str]]:
        """Every file under the root, sorted, minus SKIP_DIRS (untracked caches; tracked files there are added back). Symlinks are resolved, never skipped: a link that
        leaves the tree is a finding, a file link is scanned under the link's own path (so a visible alias of a
        truth file is visible), and a visible link to a privileged directory is a finding."""
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            here = Path(dirpath)
            for name in sorted(dirnames + filenames):
                p = here / name
                rel = p.relative_to(self.root).as_posix()
                if ".next/cache/" in rel:
                    continue
                if p.is_symlink():
                    target = p.resolve()
                    if not target.exists():
                        self.hit("symlink", rel, None, "dangling link (can't be scanned)")
                        continue
                    if not target.is_relative_to(self.root):
                        self.hit("symlink", rel, None, "points outside the repository")
                        continue
                    trel = target.relative_to(self.root).as_posix()
                    if target.is_dir():
                        holds_truth = trel in ("data", "data/generated") or _matches(trel, ("data/generated/*",))
                        if (self.privileged(trel) or holds_truth) and not self.privileged(rel):
                            self.hit("symlink", rel, None, "visible link to a privileged directory")
                        continue
                if name in filenames and p.is_file() and not rel.endswith(SKIP_SUFFIXES):
                    yield p, rel

    def visible_files(self) -> Iterator[tuple[Path, str]]:
        return ((p, rel) for p, rel in self.all_files() if not self.privileged(rel))

    def canaries(self) -> list[str]:
        """Real canaries from every split's truth. An unparsable truth file is a finding (fail closed), and a split
        with bundles but no canary is a finding: the canary rules would otherwise pass on nothing."""
        if self._real is not None:
            return self._real
        found: set[str] = set()
        gen = self.root / "data" / "generated"
        for split_dir in sorted(p for p in gen.glob("*") if p.is_dir()):
            mine = 0
            for p in sorted((split_dir / "truth").glob("*.json")):
                doc = _load(p)
                if doc is None:
                    self.hit("unreadable", p)
                elif isinstance(doc, dict) and isinstance(doc.get("canary"), str):
                    found.add(doc["canary"])
                    mine += 1
            if mine == 0 and any((split_dir / "bundles").glob("*.json")):
                self.hit("canary-missing", split_dir.relative_to(self.root).as_posix(), None,
                         "bundles but no canary in truth/")
        self._real = sorted(found)
        return self._real

    # ---- rules -------------------------------------------------------------------------------------------
    def text_rules(self) -> None:
        real = self.canaries()
        rules: dict[bool, tuple[list[re.Pattern[str]], list[str]]] = {}  # with the prefix needle or not
        for with_prefix in (True, False):
            needles = ([PREFIX] if with_prefix else []) + real
            rules[with_prefix] = (
                [re.compile(re.escape(n), re.I) for n in needles],
                sorted({e for n in needles for e in _encodings(n.encode())}),
            )
        for p, rel in self.all_files():
            self.scanned += 1
            privileged = self.privileged(rel)
            if self.run_record(rel):
                self.records += 1
                continue  # a runner grader record holds the scenario's truth (KG-15 E7), like data/generated/*/truth
            if _matches(rel, ("data/generated/*/truth",)) or (privileged and not real):
                continue  # truth holds the canaries; privileged trees are checked for real canaries only
            try:
                members = list(_contents(p))
            except Unreadable:
                if not privileged:
                    self.hit("unreadable", p)
                continue
            plain, encoded = rules[not privileged]
            real_plain, real_enc = rules[False]
            for name, text in members:
                where = rel + (f"!{name}" if name else "")
                lines, unattr = _canary_lines(text, plain, encoded)
                if lines or unattr:
                    rlines, runattr = _canary_lines(text, real_plain, real_enc) if real else ([], False)
                    if rlines or runattr:  # a collected canary is never waivable
                        self.hit("canary", where, rlines[0] if rlines else None)
                    else:
                        self.report("canary", where, lines, unattr, text)
                if privileged:
                    continue
                self.report("truth-field", where, *_truth_lines(text), text)
                if not name:
                    self.mount_rule(rel, text)
                    self.truth_path_rule(rel, text)

    def mount_rule(self, rel: str, text: str) -> None:
        """Truth must never reach a container: a Dockerfile COPY/ADD, a compose/YAML volume or a `docker run -v`
        naming data/, data/generated, data/generated/<split> or anything under a truth directory (review #55 item 4).
        A .dockerignore/.gitignore exclusion of those paths is the opposite of a mount and passes."""
        name = rel.rsplit("/", 1)[-1]
        if name in (".dockerignore", ".gitignore"):
            return
        dockerfile = name.startswith("Dockerfile") or name.endswith(".Dockerfile")
        yaml = name.endswith((".yml", ".yaml")) or name.endswith("devcontainer.json") or name == ".env" or \
            name.startswith(".env.") or name.endswith(".env")  # a .env value feeds ${VAR} mounts
        all_lines = text.splitlines()
        for n, ln in enumerate(all_lines, 1):
            copy = dockerfile and re.match(r"\s*(COPY|ADD)\s", ln, re.I) is not None
            if copy and re.search(r"(?:^|[\s/])experiments/campaigns(?:[/\s]|$)", ln):
                self.hit("mount", rel, n)  # campaign configs name the dev scenario dir: never into an image (#171)
                return
            if not (copy or yaml or MOUNT_LINE.search(ln)):
                continue
            if copy and "--from=" in ln:
                continue  # a multi-stage copy names an image path, not the build context
            for m in ABS_GENERATED.finditer(ln):  # /abs/…/data/generated[/<split>[/truth]] (review #55 round 3)
                rest = [x for x in m.group(1).split("/") if x]
                if len(rest) <= 1 or "truth" in rest:
                    self.hit("mount", rel, n)
                    return
            for m in MOUNT_TOKEN.finditer(ln):
                raw = m.group(1)
                while raw.endswith("}") and raw.count("}") > raw.count("{"):
                    raw = raw[:-1]  # the closing brace of an inline YAML map, not part of the path (review #171)
                parts = [x for x in raw.split("/") if x not in (".", "..", "") and not x.startswith("$")]
                if parts[:1] != ["data"]:
                    continue
                bare = len(parts) == 1
                if bare and not (raw.startswith((".", "$")) or copy):
                    continue  # the English word "data" in a comment
                if bare or (parts[:2] == ["data", "generated"] and (len(parts) <= 3 or "truth" in parts)):
                    if _campaign_scenarios_dir(rel, all_lines, n - 1, raw):
                        continue
                    self.hit("mount", rel, n)
                    return

    def truth_path_rule(self, rel: str, text: str) -> None:
        """Non-test code in services/*/src, apps/ or an unprivileged package that names a truth directory
        (`data/generated/<split>/truth`, or the "generated" and "truth" segments as path parts) would read truth at
        runtime (review #55 round 3 must-fix 1). Tests may name it to assert it is refused."""
        if not _is_service_code(rel):
            return
        for n, ln in enumerate(text.splitlines(), 1):
            if TRUTH_PATH.search(ln):
                self.hit("truth-path", rel, n)
                return

    def import_rule(self) -> None:
        """sl_factory / sl_eval reached from an unprivileged service, app or package: import statements (also in a
        comma list), importlib.import_module / __import__ with a literal or computed name in a file that mentions
        them, or a pyproject.toml dependency on sl-factory / sl-eval (review #55 item 3)."""
        for p, rel in self.visible_files():
            if not rel.startswith(("services/", "apps/", "packages/")):
                continue  # scripts/ and tests/ may import the factory to test it
            if p.name == "pyproject.toml":
                text = _text(p.read_bytes())
                for n, ln in enumerate(text.splitlines(), 1):
                    if PYPROJECT_DEP.search(ln.split("#", 1)[0]):
                        self.hit("import", p, n)
                        break
                continue
            if p.suffix != ".py":
                continue
            text = _text(p.read_bytes())
            if not IMPORT_HINT.search(text):
                continue
            try:
                tree = ast.parse(text)
            except SyntaxError:
                self.hit("import", p)
                continue
            for node in ast.walk(tree):
                mods: list[str] = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    mods = [node.module or ""]
                elif isinstance(node, ast.Call) and _is_dynamic_import(node.func):
                    arg = node.args[0] if node.args else None
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        mods = [arg.value]
                    else:  # a computed module name in a file that names the privileged packages
                        mods = ["sl_factory"]
                if any(m.split(".")[0] in PRIV_MODULES for m in mods):
                    self.hit("import", p, getattr(node, "lineno", None))
                    break

    def generated_rules(self) -> None:
        """Visible generated data: every JSON under data/generated/<split>/ outside truth/ (bundles, manifests,
        the committed <split>/MANIFEST.json) parses and carries only opaque ids; recorded runs parse."""
        for p, rel in self.visible_files():
            if rel.startswith("data/generated/") and p.suffix == ".json":
                doc = _load(p)
                if doc is None:
                    self.hit("unreadable", p)
                elif not _ids_opaque(doc):
                    self.hit("opaque-id", p)
            elif rel.startswith("experiments/runs/") and p.suffix in (".json", ".jsonl"):
                text = _text(p.read_bytes())
                docs = [text] if p.suffix == ".json" else [ln for ln in text.splitlines() if ln.strip()]
                for n, d in enumerate(docs, 1):
                    try:
                        json.loads(d)
                    except ValueError:
                        self.hit("unreadable", p, n if p.suffix == ".jsonl" else None)
                        break

    def overlap_rules(self) -> None:
        gen = self.root / "data" / "generated"
        prints: dict[str, dict[str, Path]] = {}
        templates: dict[str, dict[str, Path]] = {}
        for split_dir in sorted(p for p in gen.glob("*") if p.is_dir()):
            split = split_dir.name
            prints[split] = {_fingerprint(_load(p)): p for p in sorted((split_dir / "bundles").glob("*.json"))}
            templates[split] = {}
            for p in sorted((split_dir / "truth" / "explanations").glob("*.json")):
                doc = _load(p)
                if isinstance(doc, dict) and isinstance(doc.get("template_id"), str):
                    templates[split][doc["template_id"]] = p
        if not any(s in prints for s in SPLITS_SEALED):
            self.notes.append("overlap rules: no sealed split present (eval/blind not generated here)")
        for a, b in itertools.combinations(sorted(prints), 2):
            for fp, p in prints[b].items():
                if fp in prints[a]:
                    self.hit("split-overlap", p)
            for tid, p in templates[b].items():
                if tid in templates[a]:
                    self.hit("template-overlap", p)

    def run(self) -> list[str]:
        self.canaries()
        self.text_rules()
        if self.records:
            self.notes.append(f"{self.records} runner grader record(s) treated as truth (experiments/runs is "
                              "gitignored and dockerignored; records untracked)")
        self.import_rule()
        self.generated_rules()
        self.overlap_rules()
        return self.findings


def _runs_ignored(root: Path) -> bool:
    """experiments/runs is excluded from git and from every docker build context (golden rule: truth never reaches an
    image). Exact entries only; a negation (`!experiments/runs/...`) anywhere voids it."""
    def entries(name: str) -> list[str]:
        try:
            return [ln.strip() for ln in (root / name).read_text(encoding="utf-8").splitlines()]
        except OSError:
            return []
    ok = {"experiments/runs", "experiments/runs/", "/experiments/runs", "/experiments/runs/"}
    for name in (".gitignore", ".dockerignore"):
        lines = entries(name)
        if not any(ln in ok for ln in lines) or any(ln.startswith("!") and "experiments/runs" in ln for ln in lines):
            return False
    return True


def _glob_rx(pattern: str) -> re.Pattern[str]:
    """fnmatch-like, but `*` and `?` never cross `/` (review #55): `packages/contracts/*.schema.json` matches the
    top-level schemas only, not packages/contracts/tools/x.schema.json. A literal entry or one whose last segment is
    literal (`data/generated/*/truth`) also covers everything under it; a file glob (`truth_*`) covers its own
    depth only, so `truth_x/agent.json` is not privileged."""
    out = []
    for c in pattern:
        out.append("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c))
    subtree = not any(c in pattern.rsplit("/", 1)[-1] for c in "*?")
    return re.compile("^" + "".join(out) + ("(?:/.*)?$" if subtree else "$"))


_GLOBS: dict[str, re.Pattern[str]] = {}


def _matches(rel: str, patterns: tuple[str, ...]) -> bool:
    for e in patterns:
        rx = _GLOBS.get(e) or _GLOBS.setdefault(e, _glob_rx(e))
        if rx.match(rel):
            return True
    return False


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")  # byte scan: never skip a file for its encoding


def _contents(p: Path) -> Iterator[tuple[str, str]]:
    """(member name, text) pairs: the file itself, a gunzipped file, or each member of an archive. Archives and gzip
    are recognised by their magic bytes as well as the suffix, so a renamed .whl or .bin zip is still opened."""
    try:
        data = p.read_bytes()
        yield from _unpack("", data, p.suffix, 0)
    except (OSError, EOFError, zipfile.BadZipFile, gzip.BadGzipFile, zlib.error) as e:
        raise Unreadable from e
    # Unreadable from _unpack propagates as is


def _unpack(name: str, data: bytes, suffix: str, depth: int) -> Iterator[tuple[str, str]]:
    if data.startswith(OPAQUE_MAGIC) or BZ2_MAGIC.match(data) or suffix in (".xz", ".zst", ".bz2"):
        raise Unreadable(f"{name or 'file'}: compressed format the scan can't open")
    if depth < 3 and (suffix == ".gz" or data[:2] == GZIP_MAGIC):
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError, zlib.error):
            if suffix == ".gz":
                raise
    if depth < 3 and (suffix in ARCHIVES or data[:4] in ZIP_MAGIC):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members = [(i.filename, z.read(i)) for i in z.infolist()
                       if not i.is_dir() and not i.filename.endswith(SKIP_SUFFIXES)]
        for member, raw in members:
            inner = f"{name}!{member}" if name else member
            yield from _unpack(inner, raw, Path(member).suffix, depth + 1)
        return
    yield name, _text(data)


def _encodings(needle: bytes) -> set[str]:
    """Hex and base64 (standard and URL-safe, all three byte alignments) forms of a needle, trimmed to the
    characters that depend on the needle alone."""
    out = {needle.hex(), needle.hex().upper()}
    for k in range(3):
        enc = base64.b64encode(b"\0" * k + needle).decode().rstrip("=")
        body = enc[4 if k else 0 :]
        tail = (k + len(needle)) % 3
        if tail:
            body = body[: -(tail + 1)]
        if len(body) >= 8:
            out |= {body, body.replace("+", "-").replace("/", "_")}
    return out


def _unescape(text: str) -> str:
    return ESCAPE_RE.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), text)


def _canary_lines(text: str, plain: list[re.Pattern[str]], encoded: list[str]) -> tuple[list[int], bool]:
    """Lines where the canary needle appears (plain, \\u-escaped or encoded), and whether the file also carries it
    split across lines or concatenated, where no single line can be blamed (never waivable)."""
    lines = []
    for n, ln in enumerate(text.splitlines(), 1):
        un = _unescape(ln)
        joined_ln = JOIN_RE.sub("", un)  # "SLCANARY" "-x" / "SLCAN" + "ARY-" within one line
        if any(rx.search(ln) or rx.search(un) or rx.search(joined_ln) for rx in plain) or any(e in ln for e in encoded):
            lines.append(n)
    joined = JOIN_RE.sub("", _unescape(text))
    total = sum(len(rx.findall(joined)) for rx in plain) + sum(joined.count(e) for e in encoded)
    attributable = sum(len(rx.findall(JOIN_RE.sub("", _unescape(ln)))) for ln in text.splitlines() for rx in plain) + \
        sum(JOIN_RE.sub("", _unescape(ln)).count(e) for ln in text.splitlines() for e in encoded)
    return lines, total > attributable


# Library API names that contain a truth-field word but are not truth keys (review #55 round 4 must-fix 2): only
# AssertJ's assertion names (.hasRootCause, .hasRootCauseInstanceOf/ExactlyInstanceOf/Message,
# .withRootCauseInstanceOf/ExactlyInstanceOf, .havingRootCause) and the static helpers ExceptionUtils.getRootCause( /
# Throwables.getRootCause(. An instance accessor such as truth.getRootCauseLabel() or scenario.getRootCause() still
# matches, as do `rootCause`, `root_cause_label` and `x-root-cause`.
# Widening this allow-list needs a test in tests/kit/test_kg_05_leakage.py showing a real truth key is still caught.
LIBRARY_IDENT = re.compile(r"\.(?:hasRootCause(?:InstanceOf|ExactlyInstanceOf|Message)?|withRootCause(?:InstanceOf|ExactlyInstanceOf)"
                           r"|havingRootCause)(?=\s*\()"
                           r"|\b(?:ExceptionUtils|Throwables)\.getRootCause(?=\s*\()")


def _truth_search_text(ln: str) -> str:
    return LIBRARY_IDENT.sub("", ln)


def _truth_lines(text: str) -> tuple[list[int], bool]:
    """Lines naming a truth field (as written or \\u-escaped), and whether string concatenation across or within
    lines assembles one that no single line shows ("root_" + "cause")."""
    text = "\n".join(_truth_search_text(ln) for ln in text.splitlines())
    lines = [n for n, ln in enumerate(text.splitlines(), 1) if TRUTH_RE.search(ln) or TRUTH_RE.search(_unescape(ln))]
    plain = sum(len(TRUTH_RE.findall(_unescape(ln))) for ln in text.splitlines())
    joined = len(TRUTH_RE.findall(JOIN_TRUTH_RE.sub("", _unescape(text))))
    return lines, joined > plain


TEST_SEGMENTS = {"tests", "test", "__tests__", "testdata", "fixtures"}


def _is_service_code(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    if TEST_SEGMENTS & set(parts[:-1]) or name.startswith("test_") or re.search(r"[._-](test|spec)\.\w+$", name) \
            or re.search(r"Test(s)?\.\w+$", name):
        return False
    if parts[0] == "services":
        return len(parts) > 3 and parts[2] == "src"
    return parts[0] in ("apps", "packages")  # privileged packages never reach the text rules


def _contracts_privileged(root: Path) -> set[str] | None:
    """The PRIVILEGED set literal from scripts/contracts_check.py, read without importing it."""
    f = root / "scripts" / "contracts_check.py"
    if not f.is_file():
        return None
    for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PRIVILEGED" for t in node.targets):
            val = ast.literal_eval(node.value)
            return {str(v) for v in val}
    return set()


def _is_dynamic_import(func: ast.expr) -> bool:
    return (isinstance(func, ast.Name) and func.id in ("__import__", "import_module")) or (
        isinstance(func, ast.Attribute) and func.attr == "import_module")


def _load(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def _ids_opaque(doc: Any, key: str = "") -> bool:
    if isinstance(doc, dict):
        return all(_ids_opaque(v, k) for k, v in doc.items())
    if isinstance(doc, list):
        return all(_ids_opaque(v, key) for v in doc)
    if isinstance(doc, str) and ID_KEY.search(key) and key not in ("initial_state_ref",):
        return bool(OPAQUE_RE.match(doc)) and not SPLIT_WORD.search(doc)
    return True


def _fingerprint(doc: Any) -> str:
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    for rx, repl in MASKS:
        text = rx.sub(repl, text)
    return hashlib.sha256(text.encode()).hexdigest()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--require-canaries", action="store_true",
                    help="fail when no canary was collected (CI: the factory must have written truth where we look)")
    ap.add_argument("--pin", nargs=2, metavar=("RULE", "PATH"),
                    help="print the [lines=N sha=…] pin for a waiver of RULE on PATH, then exit")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    if a.pin:
        return _print_pin(root, *a.pin)
    if not root.is_dir():
        print(f"leakage-check: {root} is not a directory (empty scope fails closed)", file=sys.stderr)
        return 2
    try:
        scan = Scan(root)
    except WaiverError as e:
        print(f"leakage-check: {e}", file=sys.stderr)
        return 2
    findings = scan.run()
    for f in findings:
        print(f)
    for n in scan.notes:
        print(f"leakage-check: {n}")
    print(f"leakage-check: scanned {scan.scanned} files, {len(scan.canaries())} canaries")
    if scan.scanned == 0:
        print("leakage-check: nothing scanned (empty scope fails closed)", file=sys.stderr)
        return 2
    if a.require_canaries and not scan.canaries():
        print("leakage-check: --require-canaries and 0 canaries collected (no truth where the scan looks)",
              file=sys.stderr)
        return 1
    print(f"leakage-check: {len(findings)} finding(s)" if findings else "leakage-check: clean")
    return 1 if findings else 0


def _print_pin(root: Path, rule: str, rel: str) -> int:
    p = root / rel
    if rule not in WAIVER_KINDS or not p.is_file():
        print(f"leakage-check: --pin needs a rule in {WAIVER_KINDS} and an existing file", file=sys.stderr)
        return 2
    text = _text(p.read_bytes())
    if rule == "canary":
        lines, _ = _canary_lines(text, [re.compile(re.escape(PREFIX), re.I)], sorted(_encodings(PREFIX.encode())))
    else:
        lines, _ = _truth_lines(text)
    if not lines:
        print(f"leakage-check: {rel} has no {rule} match (no waiver needed)", file=sys.stderr)
        return 1
    print(f"[lines={len(lines)} sha={pin_lines(text, lines)}]")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
