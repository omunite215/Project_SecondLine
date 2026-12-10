"""JSON-schema validation against packages/contracts (the single source of the shapes the grader reads).

The contracts directory is `SL_CONTRACTS_DIR` when set (a campaign host), else the repo's packages/contracts.
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


def contracts_dir() -> Path:
    env = os.environ.get("SL_CONTRACTS_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[5] / "packages" / "contracts"


@cache
def _registry() -> tuple[Registry, str]:
    root = contracts_dir()
    resources = []
    for p in sorted(root.rglob("*.schema.json")):
        if "py" in p.relative_to(root).parts or "py-privileged" in p.relative_to(root).parts:
            continue
        doc = json.loads(p.read_text(encoding="utf-8"))
        resources.append((doc["$id"], Resource.from_contents(doc)))
    base = json.loads((root / "common.schema.json").read_text(encoding="utf-8"))["$id"].removesuffix(
        "common.schema.json"
    )
    return Registry().with_resources(resources), base


def id_base() -> str:
    """`$id` prefix of the contracts major in use (e.g. https://secondline.invalid/contracts/2/)."""
    return _registry()[1]


@cache
def validator(rel: str) -> Draft202012Validator:
    reg, base = _registry()
    return Draft202012Validator(reg.contents(base + rel), registry=reg)


def schema_validator(schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(schema, registry=_registry()[0])


def errors(v: Draft202012Validator, doc: Any) -> list[str]:
    found = sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(map(str, e.absolute_path)) or '/'}: {e.message[:160]}" for e in found]
