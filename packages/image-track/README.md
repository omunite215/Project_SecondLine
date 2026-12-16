# sl-image — SH-20 image track slice (ADR-020) · EXPLORATORY

Synthetic "scanned" evidence pages for one fictional bank: render → degrade → **fail-closed OCR gate**.
Not a workspace member on purpose: PyTorch (~2.5 GB) never enters CI or the agent's environment.

## What it does
1. **Render** (`render.py`): an evidence record → a 200 dpi greyscale page with a visible `SYNTHETIC` watermark and
   "FOR SIMULATION ONLY" banner. Three templates (custodian statement, broker confirmation, nostro report). Deterministic.
2. **Degrade:**
   - *Augraphy* (`data.py`): a fixed, seeded office-scan pipeline (ink bleed, paper texture, noise, drum dirt,
     brightness, JPEG). The procedural baseline.
   - *pix2pix* (`pix2pix.py`): a small conditional GAN (U-Net generator, PatchGAN discriminator, L1 + adversarial loss)
     trained on 256×256 tiles of (clean, Augraphy-degraded) pairs. **This is the learned generative model.**
3. **Gate** (`gate.py`): RapidOCR reads every field back. Any mismatch, missing or ambiguous field, or an `SLCANARY-`
   string rejects the page; the baseline page is served if it passes, otherwise **no page** (fail closed).

## Result (EXPLORATORY · 2026-12-16 · `experiments/results/sh20/metrics.json`)
Template split: trained on 120 custodian + broker pages, evaluated on **40 held-out nostro pages**; 4,000 steps,
batch 8 tiles, RTX 3050 Laptop (4 GB), seed 0.

| Generator | OCR-gate pass (n = 40) | Field CER (mean) | SSIM vs clean (mean) |
|---|---|---|---|
| Clean render (control) | 40/40 (100%) | 0.0% | 1.00 |
| Augraphy (procedural baseline) | 32/40 (80.0%) | 5.6% | 0.77 |
| pix2pix (cGAN, trained on Augraphy pairs) | 35/40 (87.5%) | 0.6% | 0.95 |

**How to read it.** pix2pix's pages stay much closer to the clean render than its teacher's (SSIM 0.95 vs 0.77): it
learned a *milder* degradation, typical of an L1-weighted pix2pix. Its higher gate-pass rate mostly reflects that. It
is **not** evidence that it models real scans better.

## Against the SH-20 done criteria
- ✅ The gate rejects a page with one changed digit and serves the baseline (`test_SH_20_gate_rejects_one_changed_digit_and_serves_the_baseline`).
- ✅ A planted canary is a leakage failure (`test_SH_20_planted_canary_is_a_leakage_failure`). The KG-05 OCR canary scan itself is not wired.
- ❌ **≥ 95% gate pass on held-out template pages: not met** (pix2pix 87.5%, Augraphy 80.0%).
- ❌ FID and KID not computed (needs Inception weights; not run today). The conditional VAE is cut. SSIM and CER are reported.
- ✅ Weights are not published or saved.

**Cut today (deadline, disclosed):** the ~300-page physical print-and-scan corpus (so pix2pix learns from Augraphy,
a procedural degrader, not real scanners); the conditional VAE; the agent image arm (EXPLORATORY-1); the evidence
tool's image variant and contracts bump; visual-injection variants (OM-16).

## Run it
```bash
uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -e . pytest
uv pip install -p .venv/bin/python torch==2.14.1 --index-url https://download.pytorch.org/whl/cu126   # for pix2pix
.venv/bin/python -m pytest -q tests                      # 11 tests; the pix2pix ones skip without torch
cd /tmp && <repo>/packages/image-track/.venv/bin/python -m sl_image.evaluate --out <repo>/experiments/results/sh20
```
Run `evaluate` from a scratch directory: Augraphy writes `augraphy_cache/` and `fonts/` into the working directory.
