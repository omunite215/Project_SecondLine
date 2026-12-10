"""OM-06: regenerate src/sl_mcp/catalog.json from packages/contracts/tools (run after any contracts bump).

uv run --package sl-mcp python services/mcp-adapter/scripts/gen_catalog.py
"""

from __future__ import annotations

from pathlib import Path

from sl_mcp import catalog

CONTRACTS = Path(__file__).resolve().parents[3] / "packages" / "contracts"

if __name__ == "__main__":
    catalog.CATALOG_PATH.write_text(catalog.render(catalog.build(CONTRACTS)), encoding="utf-8")
    print(f"wrote {catalog.CATALOG_PATH.relative_to(CONTRACTS.parents[1])}")
