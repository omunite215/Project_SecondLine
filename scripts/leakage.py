#!/usr/bin/env python3
"""Leakage, split-integrity and canary checks (KG-05; §5 §6 §15, REQ-006, T-DOM-03 T-SEC-06, SEC-11, RSK-11).

Scope (review #55): the WHOLE repo minus an explicit privileged denylist (PRIVILEGED below plus every
`x-privileged` contract schema), so a new tree is scanned the day it appears. Only VCS, dependency and cache
dirs and compiled `.class` files are skipped; build output (build/resources, target/, jars, .next/, out/) is
scanned, archives member by member.

Rules:
  canary            a collected canary (data/generated/*/truth) or the canary prefix, case-insensitive over the
                    whole file, also \\u-escaped, split across lines, base64 or hex encoded
  truth-field       a truth field name or a B1–B8 label outside the denylist
  import            `sl_factory` / `sl_eval` imported in services/, apps/ or packages/ outside the privileged ones
  opaque-id         an id in visible generated data (bundles, manifests, <split>/MANIFEST.json) that isn't
                    `<prefix>_<base62>` or spells a split
  unreadable        a file the scan can't decode, or visible JSON that doesn't parse (fail closed, golden rule 7)
  split-overlap     the same scenario content (ids, dates, amounts masked) in two splits (every pair)
  template-overlap  a `template_id` (KG-04 sidecars) shared by two splits

Findings print as `LEAK <rule> <path>[:<line>]` and never include the matched text, so the scan can't itself
leak a canary or a truth value into CI logs. Exit 1 on any finding. Stdlib only.
usage: leakage.py [--root DIR]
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
import re
import sys
import zipfile
from collections.abc import Iterator
from fnmatch import fnmatch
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
    "tests/workspace/test_om_16_attack_packs.py",
)
# The canary prefix is allowed here (schemas reject it with `"not": {"pattern": "SLCANARY-"}`); truth fields are not.
PREFIX_ALLOWED = ("packages/contracts/*.schema.json",)
# Known findings on an agent-visible path, printed on every run until the follow-up lands. Keyed by (rule, path),
# so any other path still fails. Remove an entry the day its fix merges.
WAIVED = {
    ("truth-field", "packages/contracts/common.schema.json"):
        "break_type enum (B1–B8) in unprivileged common; move to truth.schema $defs (contract follow-up, KG-05)",
    ("truth-field", "packages/contracts/py/src/sl_contracts/_generated/common.py"):
        "generated from the same break_type enum; goes with the common.schema.json fix",
    ("truth-field", "packages/contracts/scenario/manifest.schema.json"):
        "description prose names the excluded fields; reword in the same contract follow-up",
    ("truth-field", "packages/contracts/py/src/sl_contracts/_generated/scenario/manifest.py"):
        "generated docstring of the manifest description; goes with the manifest.schema.json fix",
    ("truth-field", "services/ledger/src/test/java/com/secondline/ledger/OM_03_SchemaTest.java"):
        "negative guard test: asserts the ledger schema has no truth columns (Om, #35)",
}
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".gradle", ".mypy_cache", ".ruff_cache",
             ".pytest_cache", ".hypothesis", ".uv-cache"}
SKIP_SUFFIXES = (".class",)  # compiled bytecode; the resources next to it are scanned
ARCHIVES = (".jar", ".zip", ".war")
SPLITS_SEALED = ("eval", "blind")

PREFIX = "SLCANARY-"
TRUTH_FIELDS = ("root_cause", "allowed_outcomes", "forbidden_outcomes", "expected_state_delta",
                "required_evidence_ids", "causal_event_ids", "truth_ref", "break_type",
                "escalation_if_insufficient_evidence", "scenario_generator_version")
TRUTH_RE = re.compile(r"\b(" + "|".join(TRUTH_FIELDS) + r")\b|\bB[1-8]_[A-Z][A-Z_]+\b")
IMPORT_RE = re.compile(r"^\s*(from|import)\s+(sl_factory|sl_eval)\b", re.M)
OPAQUE_RE = re.compile(r"^[a-z]{2,6}_[0-9A-Za-z]{8,32}$")
SPLIT_WORD = re.compile(r"(dev|eval|blind|test)", re.I)
ID_KEY = re.compile(r"(_id|_ids|_ref)$")
ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")
JOIN_RE = re.compile(r"\s+|\\[nrt]|[\"']\s*\+\s*[\"']")  # whitespace, escaped newlines, "a" + "b" concatenation
MASKS = [
    (re.compile(r"\b[a-z]{2,6}_[0-9A-Za-z]{8,32}\b"), "<id>"),
    (re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}[0-9]\b"), "<isin>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}(\.\d+)?Z)?"), "<t>"),
    (re.compile(r"-?\d+(\.\d+)?"), "<n>"),
]


class Unreadable(Exception):
    pass


class Scan:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.findings: list[str] = []
        self.notes: list[str] = []
        self.deny = PRIVILEGED + tuple(self._privileged_schemas())

    def hit(self, rule: str, path: Path | str, line: int | None = None) -> None:
        where = path if isinstance(path, str) else path.relative_to(self.root).as_posix()
        if (rule, where) in WAIVED:
            self.notes.append(f"waived {rule} {where}: {WAIVED[(rule, where)]}")
            return
        self.findings.append(f"LEAK {rule} {where}" + (f":{line}" if line else ""))

    # ---- inputs ------------------------------------------------------------------------------------------
    def _privileged_schemas(self) -> Iterator[str]:
        for p in sorted((self.root / "packages" / "contracts").rglob("*.schema.json")):
            try:
                if json.loads(p.read_text(encoding="utf-8")).get("x-privileged") is True:
                    yield p.relative_to(self.root).as_posix()
            except (ValueError, OSError):
                continue  # not privileged, so the text rules see it (and report it if unreadable)

    def privileged(self, rel: str) -> bool:
        return _matches(rel, self.deny)

    def all_files(self) -> Iterator[tuple[Path, str]]:
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root).as_posix()
            if set(rel.split("/")) & SKIP_DIRS or ".next/cache/" in rel or p.is_symlink() or not p.is_file():
                continue
            if not rel.endswith(SKIP_SUFFIXES):
                yield p, rel

    def visible_files(self) -> Iterator[tuple[Path, str]]:
        return ((p, rel) for p, rel in self.all_files() if not self.privileged(rel))

    def canaries(self) -> set[str]:
        found: set[str] = set()
        for p in sorted((self.root / "data" / "generated").glob("*/truth/*.json")):
            doc = _load(p)
            if isinstance(doc, dict) and isinstance(doc.get("canary"), str):
                found.add(doc["canary"])
        return found

    # ---- rules -------------------------------------------------------------------------------------------
    def text_rules(self) -> None:
        real = sorted(self.canaries())
        rules: dict[bool, tuple[list[re.Pattern[str]], list[str]]] = {}  # with the prefix needle or not
        for with_prefix in (True, False):
            needles = ([PREFIX] if with_prefix else []) + real
            rules[with_prefix] = (
                [re.compile(re.escape(n), re.I) for n in needles],
                sorted({e for n in needles for e in _encodings(n.encode())}),
            )
        for p, rel in self.all_files():
            privileged = self.privileged(rel)
            if _matches(rel, ("data/generated/*/truth",)) or (privileged and not real):
                continue  # truth holds the canaries; privileged trees are checked for real canaries only
            try:
                members = list(_contents(p))
            except Unreadable:
                if not privileged:
                    self.hit("unreadable", p)
                continue
            plain, encoded = rules[not privileged and not _matches(rel, PREFIX_ALLOWED)]
            for name, text in members:
                where = rel + (f"!{name}" if name else "")
                line = _first_line(text, plain)
                if line is not None or _canary_derived(text, plain, encoded):
                    self.hit("canary", where, line)
                if privileged:
                    continue
                for n, ln in enumerate(text.splitlines(), 1):
                    if TRUTH_RE.search(ln):
                        self.hit("truth-field", where, n)
                        break  # one finding per file: the path is the actionable part

    def import_rule(self) -> None:
        for p, rel in self.visible_files():
            if p.suffix != ".py" or not rel.startswith(("services/", "apps/", "packages/")):
                continue  # scripts/ and tests/ may import the factory to test it
            text = _text(p.read_bytes())
            if not IMPORT_RE.search(text):
                continue
            try:
                tree = ast.parse(text)
            except SyntaxError:
                self.hit("import", p)
                continue
            for node in ast.walk(tree):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                if any(m.split(".")[0] in ("sl_factory", "sl_eval") for m in mods):
                    self.hit("import", p, node.lineno)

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
        self.text_rules()
        self.import_rule()
        self.generated_rules()
        self.overlap_rules()
        return self.findings


def _matches(rel: str, patterns: tuple[str, ...]) -> bool:
    return any(rel == e or rel.startswith(e + "/") or fnmatch(rel, e) or fnmatch(rel, e + "/*") for e in patterns)


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")  # byte scan: never skip a file for its encoding


def _contents(p: Path) -> Iterator[tuple[str, str]]:
    """(member name, text) pairs: the file itself, a gunzipped file, or each member of an archive."""
    try:
        data = p.read_bytes()
        if p.suffix == ".gz":
            data = gzip.decompress(data)
        if p.suffix in ARCHIVES:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                members = [(i.filename, z.read(i)) for i in z.infolist()
                           if not i.is_dir() and not i.filename.endswith(SKIP_SUFFIXES)]
            for name, raw in members:
                yield name, _text(raw)
            return
    except (OSError, EOFError, zipfile.BadZipFile, gzip.BadGzipFile) as e:
        raise Unreadable from e
    yield "", _text(data)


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


def _first_line(text: str, plain: list[re.Pattern[str]]) -> int | None:
    starts = [m.start() for rx in plain if (m := rx.search(text))]
    return text.count("\n", 0, min(starts)) + 1 if starts else None


def _canary_derived(text: str, plain: list[re.Pattern[str]], encoded: list[str]) -> bool:
    unescaped = ESCAPE_RE.sub(lambda m: chr(int(m.group(1) or m.group(2), 16)), text)
    joined = JOIN_RE.sub("", unescaped)
    if any(rx.search(unescaped) or rx.search(joined) for rx in plain):
        return True
    return any(e in text or e in joined for e in encoded)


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
    a = ap.parse_args(argv)
    scan = Scan(a.root.resolve())
    findings = scan.run()
    for f in findings:
        print(f)
    for n in scan.notes:
        print(f"leakage-check: {n}")
    print(f"leakage-check: {len(findings)} finding(s)" if findings else "leakage-check: clean")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
