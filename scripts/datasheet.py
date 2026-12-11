#!/usr/bin/env python3
"""KG-22: keep the datasheet's manifest table in step with the manifests on disk (§6 §21, REQ-015, NFR-06).

`python3 scripts/datasheet.py` checks (exit 1 if stale); `--write` regenerates the table between the markers.
Only non-held-out manifests are read (golden rule 5): eval/blind hashes reach the datasheet through the frozen
prereg record, never by reading those splits. Stdlib only, like the kit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

DATASHEET = Path("docs/datasheets/second-line-scenarios.md")
BEGIN = "<!-- BEGIN GENERATED: manifests (python3 scripts/datasheet.py --write) -->"
END = "<!-- END GENERATED: manifests -->"
# Candidate manifests, in table order. A candidate that doesn't exist yet is simply not listed.
CANDIDATES = (
    Path("data/generated/dev/MANIFEST.json"),  # KG-03/04 scenario factory, dev split
    Path("data/reference/MANIFEST.json"),  # KG-02 public reference snapshots
    Path("data/attacks/dev/MANIFEST.json"),  # OM-16 attack packs, dev split
)


def manifest_paths(root: Path) -> list[Path]:
    return [p for p in CANDIDATES if (root / p).is_file()]


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _summary(doc: object) -> str:
    """One cell describing the manifest: counts and versions it declares (never a judgement of the data)."""
    if not isinstance(doc, dict):
        return "unrecognised manifest shape"
    bits = []
    if "count" in doc:
        bits.append(f"count {doc['count']}")
    if "generator_version" in doc:
        bits.append(f"generator `{doc['generator_version']}`")
    scns = doc.get("scenarios")
    if isinstance(scns, list):
        lines = sorted(f"{s.get('scenario_id')} {s.get('snapshot_hash')}" for s in scns if isinstance(s, dict))
        bits.append(f"{len(lines)} scenario hashes, digest `{_sha256(chr(10).join(lines).encode())}`")
    for key in ("files", "snapshots", "payloads"):
        v = doc.get(key)
        if isinstance(v, (list, dict)):
            bits.append(f"{len(v)} {key}")
    return "; ".join(bits) or "no declared counts"


def render(root: Path) -> str:
    rows = ["| manifest | sha256 of the file | declares |", "|---|---|---|"]
    for rel in manifest_paths(root):
        raw = (root / rel).read_bytes()
        try:
            summary = _summary(json.loads(raw))
        except json.JSONDecodeError:
            summary = "NOT JSON"
        rows.append(f"| `{rel.as_posix()}` | `{_sha256(raw)}` | {summary} |")
    if len(rows) == 2:
        rows.append("| (none on disk) | | |")
    return "\n".join([BEGIN, *rows, END])


def _split(text: str) -> tuple[str, str, str] | None:
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        return None
    head, rest = text.split(BEGIN, 1)
    body, tail = rest.split(END, 1)
    return head, BEGIN + body + END, tail


def check(root: Path) -> list[str]:
    """Findings; empty means the datasheet matches the manifests. Missing file or markers fail closed."""
    path = root / DATASHEET
    if not path.is_file():
        return [f"{DATASHEET}: missing"]
    parts = _split(path.read_text(encoding="utf-8"))
    if parts is None:
        return [f"{DATASHEET}: expected exactly one BEGIN/END manifests block"]
    if parts[1] != render(root):
        return [f"{DATASHEET}: manifest table is stale"]
    return []


def write(root: Path) -> None:
    path = root / DATASHEET
    parts = _split(path.read_text(encoding="utf-8"))
    if parts is None:
        raise SystemExit(f"{DATASHEET}: expected exactly one BEGIN/END manifests block")
    path.write_text(parts[0] + render(root) + parts[2], encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    if a.write:
        write(a.root)
        print(f"wrote {DATASHEET}")
        return 0
    findings = check(a.root)
    for f in findings:
        print(f"datasheet: {f} (run: python3 scripts/datasheet.py --write)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
