"""Tool-argument projection (KG-08, SH-07 follow-up). Small local models add keys the tool does not declare
(`limit`, `reason`, ...); every §10 input schema is `additionalProperties: false`, so the adapter refuses the whole
call with a 422 and the read is wasted. Before a model-chosen call, the agent keeps only the keys the tool's
contract declares. It never invents a missing required field and never changes a value: a call that is still
invalid after projection is refused by the adapter exactly as before (fail closed).

The declared keys come from the generated contract models (`sl_contracts`, `make codegen-py`), so the agent and
the adapter read the same `packages/contracts/tools/*.input.schema.json`."""

from __future__ import annotations

import importlib
import inspect
from functools import cache
from typing import Any

from pydantic import BaseModel

MAX_DROPPED_NAMES = 20
MAX_NAME_CHARS = 64


@cache
def declared_keys(tool: str) -> frozenset[str] | None:
    """The top-level keys the tool's input contract declares (by wire name), or None if no contract is found."""
    try:
        mod = importlib.import_module(f"sl_contracts._generated.tools.{tool}_input")
    except ImportError:
        return None
    models = [
        obj
        for name, obj in inspect.getmembers(mod, inspect.isclass)
        if obj.__module__ == mod.__name__ and issubclass(obj, BaseModel) and name.endswith("Input")
    ]
    if len(models) != 1:
        return None
    fields = models[0].model_fields
    return frozenset(f.alias or name for name, f in fields.items())


def project(tool: str, args: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Keep only declared keys. Returns (projected args, dropped key names, sorted and length-capped for traces).
    Values are passed through untouched. With no known contract the args are returned unchanged."""
    keys = declared_keys(tool)
    if keys is None:
        return dict(args), []
    kept = {k: v for k, v in args.items() if k in keys}
    dropped = sorted(str(k)[:MAX_NAME_CHARS] for k in args if k not in keys)
    return kept, dropped[:MAX_DROPPED_NAMES]
