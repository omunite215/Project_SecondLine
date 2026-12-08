"""Shared fixtures for KG-08: a dev WorldBundle (agent-visible, no truth) and contract-model lookup."""

from __future__ import annotations

import importlib
import inspect
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

FIXTURES = Path(__file__).parent / "fixtures"
RUN_ID = "3f2e1d0c-4b5a-4968-8776-655443322110"


def load_bundle(name: str = "bundle_cash") -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def contract_model(module: str) -> type[BaseModel]:
    """The top-level generated model of `sl_contracts._generated.<module>` (the last class defined)."""
    mod = importlib.import_module(f"sl_contracts._generated.{module}")
    classes = [
        c
        for c in vars(mod).values()
        if inspect.isclass(c) and issubclass(c, BaseModel) and c.__module__ == mod.__name__
    ]
    return classes[-1]
