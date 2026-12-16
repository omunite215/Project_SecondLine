"""Deterministic page renderer: an evidence record → a 200 dpi greyscale page with a visible SYNTHETIC watermark.

Fictional bank names and SLX identifiers only (ADR-020 step 1): no real logos, letterheads, accounts or signatures.
Three templates with different layouts, so the generator can be evaluated on a held-out template (template split).
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1654, 1100          # A4 width at 200 dpi; the top part of the page, where the fields are
BANK = "NORTHEASTERN SYNTHETIC BANK"
FIELDS = ("isin", "quantity", "price", "amount", "settle_date")
LABELS = {"isin": "ISIN", "quantity": "QUANTITY", "price": "PRICE", "amount": "AMOUNT", "settle_date": "SETTLE DATE"}
TEMPLATES = ("custodian", "broker", "nostro")
_TITLES = {"custodian": "CUSTODIAN STATEMENT", "broker": "BROKER CONFIRMATION", "nostro": "NOSTRO ACTIVITY REPORT"}


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)   # Pillow's bundled font: byte-identical output for a pinned Pillow


def page(rec: dict[str, str], extra_line: str | None = None) -> Image.Image:
    t = rec["template"]
    if t not in TEMPLATES:
        raise ValueError(f"unknown template {t!r}")
    img = Image.new("L", (WIDTH, HEIGHT), 255)
    d = ImageDraw.Draw(img)
    body, small = _font(30), _font(24)
    d.text((80, 60), f"{BANK} - {_TITLES[t]}", fill=0, font=_font(34))
    d.text((80, 120), "FOR SIMULATION ONLY - NOT A REAL DOCUMENT", fill=60, font=small)
    if t == "custodian":                  # one field per line, label then value
        pos = [(80, 220 + 80 * i) for i in range(len(FIELDS))]
    elif t == "broker":                   # two columns
        pos = [(80 + 760 * (i % 2), 220 + 110 * (i // 2)) for i in range(len(FIELDS))]
    else:                                 # nostro: a ruled table
        pos = [(120, 260 + 90 * i) for i in range(len(FIELDS))]
        for i in range(len(FIELDS) + 1):
            d.line((100, 245 + 90 * i, 1500, 245 + 90 * i), fill=120, width=2)
    for (x, y), f in zip(pos, FIELDS, strict=True):
        d.text((x, y), f"{LABELS[f]} {rec[f]}", fill=0, font=body)
    if extra_line:
        d.text((80, 760), extra_line, fill=0, font=body)
    d.text((1000, 940), "SYNTHETIC", fill=170, font=_font(90))
    return img
