"""KG-08 pytest fixtures (helpers live in agent_testlib, importable under --import-mode=importlib)."""

from __future__ import annotations

from typing import Any

import pytest
from agent_testlib import load_bundle


@pytest.fixture
def bundle() -> dict[str, Any]:
    return load_bundle()
