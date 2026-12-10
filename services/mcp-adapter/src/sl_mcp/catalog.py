"""OM-06 §10: the tool catalog the adapter serves, generated from packages/contracts/tools.

`build()` runs at dev time (scripts/gen_catalog.py) and inlines every tool schema with only the
`$defs` it reaches, so the image ships one self-contained `catalog.json` and no contracts tree.
`load()` is what the server uses. A drift test keeps the two equal.
"""

from __future__ import annotations

import copy
import json
from functools import cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).with_name("catalog.json")
DESCRIPTIONS = Path(__file__).resolve().parents[2] / "descriptions"  # dev tree only; folded into catalog.json
_DROP = ("$id", "$schema")
# Schema prose and negative constraints are contract internals (cause taxonomy, Truth, split names, ADR/card ids
# — found by the OM-06 leakage audit). The agent gets structure only: types, enums, patterns, required fields.
# Tool-level text comes from the reviewed descriptions/<tool>.md. Enforcement stays in the gateway and ledger.
_AGENT_HIDDEN = frozenset({"description", "title", "$comment", "examples", "not"})
_NAME_MAPS = frozenset({"properties", "patternProperties"})  # keys inside are field names, not keywords


@cache
def _load_cached() -> str:
    return CATALOG_PATH.read_text(encoding="utf-8")


def load() -> dict[str, Any]:
    """The committed catalog (a fresh copy each call, so callers can't mutate the cache)."""
    data: dict[str, Any] = json.loads(_load_cached())
    return data


def build(contracts: Path, descriptions: Path = DESCRIPTIONS) -> dict[str, Any]:
    index = json.loads((contracts / "tools" / "INDEX.json").read_text(encoding="utf-8"))
    tools: dict[str, Any] = {}
    for name in sorted(index["tools"]):
        entry = index["tools"][name]
        tools[name] = {
            "risk": entry["risk"],
            "description": (descriptions / f"{name}.md").read_text(encoding="utf-8").strip(),
            "input_schema": _bundle(contracts / "tools" / entry["input"]),
            "output_schema": _bundle(contracts / "tools" / entry["output"]),
        }
    errors = json.loads((contracts / "error_response.schema.json").read_text(encoding="utf-8"))
    return {
        "contracts_version": (contracts / "VERSION").read_text(encoding="utf-8").strip(),
        "error_codes": sorted(errors["properties"]["error_code"]["enum"]),
        "tools": tools,
    }


def render(catalog: dict[str, Any]) -> str:
    return json.dumps(catalog, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


class _Bundler:
    """Rewrites every $ref to a local `#/$defs/<name>`, pulling in only what is reachable."""

    def __init__(self) -> None:
        self.defs: dict[str, Any] = {}
        self.keys: dict[tuple[Path, str], str] = {}

    def key_for(self, file: Path, pointer: str) -> str:
        if (file, pointer) in self.keys:
            return self.keys[(file, pointer)]
        base = pointer.rsplit("/", 1)[-1] if pointer else file.name.removesuffix(".schema.json")
        key, n = base, 2
        while key in self.defs or key in self.keys.values():
            key, n = f"{base}_{n}", n + 1
        self.keys[(file, pointer)] = key
        self.defs[key] = None  # reserve before recursing (cycles)
        self.defs[key] = self.rewrite(file, _resolve(file, pointer))
        return key

    def rewrite(self, file: Path, node: Any) -> Any:
        if isinstance(node, list):
            return [self.rewrite(file, v) for v in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in _DROP or k == "$defs" or k in _AGENT_HIDDEN or k.startswith("x-"):
                continue
            if k in _NAME_MAPS and isinstance(v, dict):
                out[k] = {name: self.rewrite(file, sub) for name, sub in v.items()}
                continue
            if k == "$ref":
                target, _, pointer = v.partition("#")
                tfile = (file.parent / target).resolve() if target else file
                out[k] = f"#/$defs/{self.key_for(tfile, pointer)}"
            else:
                out[k] = self.rewrite(file, v)
        return out


def _resolve(file: Path, pointer: str) -> Any:
    node: Any = json.loads(file.read_text(encoding="utf-8"))
    for part in [p for p in pointer.split("/") if p]:
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return copy.deepcopy(node)


def _bundle(path: Path) -> dict[str, Any]:
    b = _Bundler()
    path = path.resolve()
    schema: dict[str, Any] = b.rewrite(path, json.loads(path.read_text(encoding="utf-8")))
    schema.setdefault("type", "object")  # MCP requires an object input/output schema; allOf members are objects
    if b.defs:
        schema["$defs"] = dict(sorted(b.defs.items()))
    return schema
