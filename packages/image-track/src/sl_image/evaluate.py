"""SH-20 run: train pix2pix on train-template pairs, evaluate Augraphy vs pix2pix on held-out-template pages.

Per generator: OCR-gate pass rate (every numeric field exact), field-level OCR CER, and SSIM against the clean page.
Writes metrics.json + a few sample PNGs. Label: EXPLORATORY (ADR-020); synthetic pages only; weights not saved.
FID/KID are not computed (needs Inception weights; not run today) and the conditional VAE is cut: both disclosed.
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path

import numpy as np
from PIL import Image
from skimage.metrics import structural_similarity

from sl_image import data, gate, render


def cer(got: str, want: str) -> float:
    prev = list(range(len(want) + 1))
    for i, c in enumerate(got, 1):
        cur = [i]
        for j, d in enumerate(want, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (c != d)))
        prev = cur
    return prev[-1] / max(len(want), 1)


def score(pages: list[tuple[dict[str, str], np.ndarray, np.ndarray]]) -> dict[str, float]:
    passed, cers, ssims = 0, [], []
    for rec, clean, out in pages:
        v = gate.check(out, rec)
        passed += v.ok
        want = "|".join(rec[f] for f in render.FIELDS)
        cers.append(cer("|".join(v.read.get(f) or "" for f in render.FIELDS), want))
        ssims.append(structural_similarity(clean, out, data_range=255))
    n = len(pages)
    return {
        "pages": n,
        "gate_pass_rate": passed / n,
        "field_cer_mean": float(np.mean(cers)),
        "ssim_vs_clean_mean": float(np.mean(ssims)),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=int, default=120)
    ap.add_argument("--heldout", type=int, default=40)
    ap.add_argument("--steps", type=int, default=4000)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    train = data.pairs(a.train, data.TRAIN_TEMPLATES, seed=1)
    held = data.pairs(a.heldout, data.HELDOUT_TEMPLATES, seed=2)
    t_data = time.time() - t0

    import torch

    from sl_image import pix2pix

    t1 = time.time()
    g = pix2pix.train([(c, d) for _, c, d in train], a.steps)
    t_train = time.time() - t1
    gen = [(rec, clean, pix2pix.degrade(g, clean)) for rec, clean, _ in held]
    res = {
        "label": "EXPLORATORY (ADR-020, SH-20 slice)",
        "split": {
            "train_templates": list(data.TRAIN_TEMPLATES),
            "heldout_templates": list(data.HELDOUT_TEMPLATES),
            "train_pages": a.train,
            "heldout_pages": a.heldout,
        },
        "generators": {
            "clean_render (control)": score([(r, c, c) for r, c, _ in held]),
            "augraphy (procedural baseline)": score(held),
            "pix2pix (cGAN, trained on augraphy pairs)": score(gen),
        },
        "pix2pix": {
            "steps": a.steps,
            "batch_tiles": 8,
            "tile": pix2pix.TILE,
            "train_seconds": round(t_train, 1),
            "params_generator": sum(p.numel() for p in g.parameters()),
        },
        "not_computed": ["FID", "KID (needs Inception weights; not run today)", "conditional VAE (cut today)"],
        "limits": "pix2pix learns from Augraphy outputs, so it imitates a procedural degrader, not real scanners; "
        "no physical print-and-scan corpus. Synthetic fictional-bank pages only. Weights not saved.",
        "env": {
            "torch": torch.__version__,
            "cuda": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
            "python": platform.python_version(),
            "data_seconds": round(t_data, 1),
        },
    }
    (a.out / "metrics.json").write_text(json.dumps(res, indent=2) + "\n")
    for k, (_rec, clean, out) in enumerate(gen[:2]):
        aug = held[k][2]
        strip = np.concatenate([clean, aug, out], axis=1)[:700]
        Image.fromarray(strip).resize((strip.shape[1] // 3, strip.shape[0] // 3)).save(a.out / f"sample_{k}.png")
    print(json.dumps(res["generators"], indent=2))


if __name__ == "__main__":
    main()
