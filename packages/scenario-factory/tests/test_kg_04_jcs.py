"""KG-04 / OM-15 handoff (SEC-14): the split MANIFEST `snapshot_hash` is sha256 over the bundle's RFC 8785 JCS,
the digest the ledger checks on `:load?bundle_sha256=`. Pinned against the SH-08 JCS vectors."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sl_factory.canonical import dumps

ROOT = Path(__file__).resolve().parents[3]
CASES = json.loads((ROOT / "packages/contracts/test-vectors/receipts/jcs.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_KG_04_canonical_bytes_equal_rfc8785_jcs(case: dict) -> None:
    assert dumps(json.loads(case["input"])).decode() == case["canonical"]
