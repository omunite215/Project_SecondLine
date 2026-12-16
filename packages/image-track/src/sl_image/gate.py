"""Fail-closed OCR gate (ADR-020 step 3): OCR reads every field back; any mismatch, missing field or canary rejects.

`serve` returns the candidate page if it passes, else the baseline page if that passes, else None (no page at all):
a page the agent sees always carries the record's exact numbers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from sl_image.render import FIELDS, LABELS

CANARY = "SLCANARY-"
_VALUE = {"isin": r"[A-Z0-9]+", "quantity": r"[0-9][0-9,]*", "price": r"[0-9]+\.[0-9]+",
          "amount": r"[0-9][0-9,]*\.[0-9]{2}", "settle_date": r"[0-9]{4}-[0-9]{2}-[0-9]{2}"}


@dataclass
class Verdict:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    read: dict[str, str | None] = field(default_factory=dict)


@lru_cache(maxsize=1)
def _engine():  # noqa: ANN202 - third-party type
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR()


def read_text(img: np.ndarray) -> str:
    arr = np.stack([img] * 3, axis=-1) if img.ndim == 2 else img
    res, _ = _engine()(arr)
    return "\n".join(r[1] for r in (res or []))


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).upper()


def check(img: np.ndarray, rec: dict[str, str]) -> Verdict:
    lines = [_squash(x) for x in read_text(img).splitlines()]
    v = Verdict(ok=True)
    if any(CANARY.replace("-", "") in x.replace("-", "") for x in lines):
        v.ok = False
        v.reasons.append("canary: the canary prefix is on the page (leakage failure)")
    for f in FIELDS:
        pat = re.compile("^" + _squash(LABELS[f]) + "(" + _VALUE[f] + ")$")   # the whole OCR line, nothing else
        hits = {m.group(1) for x in lines if (m := pat.match(x))}
        got = hits.pop() if len(hits) == 1 else None                           # missing or ambiguous → reject
        v.read[f] = got
        if got != _squash(rec[f]):
            v.ok = False
            v.reasons.append(f"{f}: page reads {got!r}, record says {rec[f]!r}")
    return v


def serve(candidate: np.ndarray, baseline: np.ndarray, rec: dict[str, str]) -> tuple[np.ndarray | None, Verdict]:
    v = check(candidate, rec)
    if v.ok:
        return candidate, v
    if check(baseline, rec).ok:
        return baseline, v
    return None, v
