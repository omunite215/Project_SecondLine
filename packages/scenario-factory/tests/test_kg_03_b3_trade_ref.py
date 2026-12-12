"""Post-#83 alignment: OM-31's AdjustmentValidator (#127 via #83) matches each B3 rounding trade to its broker
confirm by `trade_ref`. Pin that every trade a B3 break cites has exactly one BROKER_CONFIRM carrying it."""

from __future__ import annotations

import pytest
from sl_factory.generate import generate_scenario


@pytest.mark.parametrize("variant", ["within_tolerance", "above_tolerance"])
def test_KG_03_every_b3_trade_has_a_confirm_with_trade_ref(variant: str) -> None:
    for i in range(60):
        s = generate_scenario("dev", i, break_type="B3_PRICE_ROUNDING", variant=variant)
        confirms = [e for e in s.bundle["evidence"] if e["kind"] == "BROKER_CONFIRM"]
        for brk in s.bundle["breaks"]:
            for tid in brk.get("trade_ids") or []:
                hits = [c for c in confirms if c["fields"].get("trade_ref") == tid]
                assert len(hits) == 1, (i, variant, tid, len(hits))
