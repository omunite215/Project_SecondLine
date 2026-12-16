"""SH-20 (ADR-020, EXPLORATORY): the fail-closed OCR gate and the renderer. §6 §10 §13 §15."""

from __future__ import annotations

import numpy as np
import pytest
from sl_image import gate, render

REC = {
    "template": "custodian",
    "isin": "SLX0000A1B2",
    "quantity": "290",
    "price": "101.2500",
    "amount": "29362.50",
    "settle_date": "2026-12-14",
}


def test_SH_20_render_is_deterministic_and_watermarked() -> None:
    a, b = render.page(REC), render.page(REC)
    assert np.array_equal(np.asarray(a), np.asarray(b))
    assert "SYNTHETIC" in gate.read_text(np.asarray(a))


def test_SH_20_gate_passes_an_exact_page() -> None:
    v = gate.check(np.asarray(render.page(REC)), REC)
    assert v.ok, v.reasons


def test_SH_20_gate_rejects_one_changed_digit_and_serves_the_baseline() -> None:
    """ADR-020 step 3: any numeric mismatch rejects the page; the baseline page is served instead."""
    tampered = render.page({**REC, "quantity": "291"})  # the page shows 291, the record says 290
    baseline = render.page(REC)
    served, v = gate.serve(np.asarray(tampered), np.asarray(baseline), REC)
    assert not v.ok and any("quantity" in r for r in v.reasons)
    assert served is not None and np.array_equal(served, np.asarray(baseline))


def test_SH_20_gate_fails_closed_when_the_baseline_also_fails() -> None:
    bad = np.asarray(render.page({**REC, "amount": "29362.51"}))
    served, v = gate.serve(bad, bad, REC)
    assert served is None and not v.ok


def test_SH_20_planted_canary_is_a_leakage_failure() -> None:
    page = np.asarray(render.page(REC, extra_line="REF SLCANARY-7F3A"))
    v = gate.check(page, REC)
    assert not v.ok and any("canary" in r for r in v.reasons)


@pytest.mark.parametrize("template", render.TEMPLATES)
def test_SH_20_every_template_renders_and_passes(template: str) -> None:
    rec = {**REC, "template": template}
    assert gate.check(np.asarray(render.page(rec)), rec).ok
