"""Unit manifests (KG-15 E7, NFR-06): build, validate, check. No manifest, or an invalid one, = the unit doesn't
count: `check` lists it and the unit is excluded and counted, never silently dropped."""

from __future__ import annotations

import functools
import hashlib
import json
import socket
import subprocess
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sl_eval.runner.config import REPO

JSON = dict[str, Any]
SCHEMA_PATH = Path(__file__).parent / "schemas" / "unit_manifest.schema.json"
CONTRACTS = REPO / "packages" / "contracts"


@functools.cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def errors(doc: Any) -> list[str]:
    return [
        f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
        for e in sorted(_validator().iter_errors(doc), key=lambda e: list(e.absolute_path))
    ]


@functools.cache
def contracts_version() -> str:
    return (CONTRACTS / "VERSION").read_text(encoding="utf-8").strip()


@functools.cache
def tool_schema_hash() -> str:
    """Hash of the agent-facing tool schemas (packages/contracts/tools). The real stack's `list_tools` answer is
    generated from the same files (OM-06), so this pins what the model could call."""
    h = hashlib.sha256()
    root = CONTRACTS / "tools"
    for p in sorted(root.rglob("*.json")):
        h.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()


@functools.cache
def git_state() -> JSON:
    try:
        sha = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "-C", str(REPO), "rev-parse", "HEAD"],  # noqa: S607 - git from PATH, like the Makefile
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(  # noqa: S603 - fixed argv, no shell
                ["git", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no"],  # noqa: S607
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            ).stdout.strip()
        )
        return {"sha": sha, "dirty": dirty}
    except (OSError, subprocess.SubprocessError):
        return {"sha": "unknown", "dirty": None}


def host() -> str:
    return socket.gethostname() or "unknown-host"


def write(path: Path, doc: JSON) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_valid(path: Path) -> tuple[JSON | None, list[str]]:
    if not path.is_file():
        return None, ["missing"]
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, [f"unreadable: {e}"]
    errs = errors(doc)
    return (doc if not errs else None), errs
