"""Synthetic records and (clean, degraded) page pairs. Template split: train on custodian + broker, hold out nostro."""

from __future__ import annotations

import random

import numpy as np

from sl_image import render

TRAIN_TEMPLATES = ("custodian", "broker")
HELDOUT_TEMPLATES = ("nostro",)


def record(rng: random.Random, template: str) -> dict[str, str]:
    qty = rng.randint(1, 99) * 10
    price = f"{rng.randint(5, 900)}.{rng.randint(0, 9999):04d}"
    amount = f"{qty * float(price):.2f}"  # display only; the gate compares strings, never floats money
    return {
        "template": template,
        "isin": f"SLX{rng.randint(0, 10**8 - 1):08d}",
        "quantity": str(qty),
        "price": price,
        "amount": amount,
        "settle_date": f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
    }


def augraphy_degrade(img: np.ndarray, seed: int) -> np.ndarray:
    """The procedural baseline (ADR-020): Augraphy's default pipeline, seeded so a page degrades the same way twice."""
    import augraphy

    random.seed(seed)
    np.random.seed(seed % 2**32)
    # A fixed office-scan pipeline, not augraphy.default_augraphy_pipeline(): the default can pick BadPhotoCopy,
    # which crashes under numba with numpy 2.5, and geometric augmentations would misalign the training pairs.
    pipe = augraphy.AugraphyPipeline(
        ink_phase=[augraphy.InkBleed(p=0.7)],
        paper_phase=[augraphy.NoiseTexturize(p=0.8), augraphy.SubtleNoise(p=0.8)],
        post_phase=[augraphy.DirtyDrum(p=0.3), augraphy.Brightness(p=0.6), augraphy.Jpeg(p=0.8)],
    )
    out = pipe(np.stack([img] * 3, axis=-1))
    return np.asarray(out)[..., 0] if np.asarray(out).ndim == 3 else np.asarray(out)


def pairs(n: int, templates: tuple[str, ...], seed: int) -> list[tuple[dict[str, str], np.ndarray, np.ndarray]]:
    rng = random.Random(seed)  # noqa: S311 - seeded synthetic test data, not cryptography
    out = []
    for i in range(n):
        rec = record(rng, templates[i % len(templates)])
        clean = np.asarray(render.page(rec))
        out.append((rec, clean, augraphy_degrade(clean, seed * 100_000 + i)))
    return out
