"""SH-20: the pix2pix generator keeps page geometry (skipped where torch isn't installed, e.g. CI)."""

from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from sl_image import evaluate, pix2pix, render  # noqa: E402


def test_SH_20_generator_maps_a_tile_to_a_tile() -> None:
    g = pix2pix.Generator().eval()
    assert g(torch.zeros(2, 1, pix2pix.TILE, pix2pix.TILE)).shape == (2, 1, pix2pix.TILE, pix2pix.TILE)


def test_SH_20_degrade_keeps_the_page_shape() -> None:
    page = np.asarray(
        render.page(
            {
                "template": "nostro",
                "isin": "SLX00000001",
                "quantity": "10",
                "price": "1.0000",
                "amount": "10.00",
                "settle_date": "2026-01-01",
            }
        )
    )
    out = pix2pix.degrade(pix2pix.Generator().eval(), page, device="cpu")
    assert out.shape == page.shape and out.dtype == np.uint8


def test_SH_20_cer() -> None:
    assert evaluate.cer("290", "290") == 0 and evaluate.cer("291", "290") == pytest.approx(1 / 3)
