#!/usr/bin/env python3
"""OM-19: refuse `make up` when a key file the compose stack bind-mounts is missing or is a directory.

Docker Desktop creates a missing bind source as an empty, root-owned directory, whatever the compose syntax (short,
long, or `secrets:`), and the service then fails on a directory where its key should be. This runs before `up`, so a
missing key is reported by name and Docker never gets the chance to create that directory.

Only the file type is checked (stat). No key is read or printed.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SOURCE = re.compile(r"(?:source:\s*|-\s*)(\.\./\.\./secrets/[\w.-]+)")


def problems(root: Path) -> list[str]:
    compose = root / "infra/compose/docker-compose.yml"
    out = []
    for rel in sorted(set(SOURCE.findall(compose.read_text()))):
        path = (compose.parent / rel).resolve()
        name = path.relative_to(root.resolve()).as_posix()
        if path.is_dir():
            out.append(f"{name} is a directory (an earlier `up` let Docker create it): run make bootstrap")
        elif not path.is_file():
            out.append(f"{name} is missing: run make bootstrap")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Refuse `make up` when a mounted key file is missing or a directory.")
    ap.add_argument("--root", default=Path(__file__).resolve().parents[1], type=Path)
    found = problems(ap.parse_args(argv).root)
    for p in found:
        print(p)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
