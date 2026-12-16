"""A small pix2pix (conditional GAN: U-Net generator + PatchGAN discriminator, L1 + adversarial loss) that learns
clean page → scanned-looking page on 256×256 greyscale tiles. EXPLORATORY (ADR-020). Weights are not published.

Trained on Augraphy-degraded pairs (no physical print-and-scan corpus today), so it learns to imitate a procedural
degrader, not real scanners: stated wherever its numbers appear.
"""
from __future__ import annotations

import numpy as np
import torch
from torch import nn

TILE = 256


def _down(i: int, o: int, norm: bool = True) -> nn.Sequential:
    layers: list[nn.Module] = [nn.Conv2d(i, o, 4, 2, 1, bias=not norm)]
    if norm:
        layers.append(nn.BatchNorm2d(o))
    layers.append(nn.LeakyReLU(0.2))
    return nn.Sequential(*layers)


def _up(i: int, o: int) -> nn.Sequential:
    return nn.Sequential(nn.ConvTranspose2d(i, o, 4, 2, 1, bias=False), nn.BatchNorm2d(o), nn.ReLU())


class Generator(nn.Module):
    def __init__(self, w: int = 32) -> None:
        super().__init__()
        self.d = nn.ModuleList([_down(1, w, False), _down(w, w * 2), _down(w * 2, w * 4), _down(w * 4, w * 8),
                                _down(w * 8, w * 8)])
        self.u = nn.ModuleList([_up(w * 8, w * 8), _up(w * 16, w * 4), _up(w * 8, w * 2), _up(w * 4, w)])
        self.out = nn.Sequential(nn.ConvTranspose2d(w * 2, 1, 4, 2, 1), nn.Tanh())

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        skips = []
        for d in self.d:
            x = d(x)
            skips.append(x)
        skips = skips[:-1][::-1]
        for u, s in zip(self.u, skips, strict=True):
            x = torch.cat([u(x), s], 1)
        return self.out(x)


class Discriminator(nn.Module):   # 70×70-style PatchGAN on (input, output) pairs
    def __init__(self, w: int = 32) -> None:
        super().__init__()
        self.net = nn.Sequential(_down(2, w, False), _down(w, w * 2), _down(w * 2, w * 4),
                                 nn.Conv2d(w * 4, 1, 4, 1, 1))

    def forward(self, a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
        return self.net(torch.cat([a, b], 1))


def _to_t(a: np.ndarray) -> torch.Tensor:
    return torch.from_numpy(a.astype(np.float32) / 127.5 - 1.0)


def tiles(clean: np.ndarray, deg: np.ndarray, n: int, rng: np.random.Generator) -> tuple[torch.Tensor, torch.Tensor]:
    h, w = clean.shape
    ys, xs = rng.integers(0, h - TILE, n), rng.integers(0, w - TILE, n)
    a = np.stack([clean[y:y + TILE, x:x + TILE] for y, x in zip(ys, xs, strict=True)])[:, None]
    b = np.stack([deg[y:y + TILE, x:x + TILE] for y, x in zip(ys, xs, strict=True)])[:, None]
    return _to_t(a), _to_t(b)


def train(pairs: list[tuple[np.ndarray, np.ndarray]], steps: int, seed: int = 0, device: str = "cuda",
          log=print) -> Generator:  # noqa: ANN001
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    g, d = Generator().to(device), Discriminator().to(device)
    og = torch.optim.Adam(g.parameters(), 2e-4, betas=(0.5, 0.999))
    od = torch.optim.Adam(d.parameters(), 2e-4, betas=(0.5, 0.999))
    bce, l1 = nn.BCEWithLogitsLoss(), nn.L1Loss()
    for step in range(steps):
        i = int(rng.integers(len(pairs)))
        a, b = (t.to(device) for t in tiles(*pairs[i], 8, rng))
        fake = g(a)
        pr, pf = d(a, b), d(a, fake.detach())
        ld = (bce(pr, torch.ones_like(pr)) + bce(pf, torch.zeros_like(pf))) / 2
        od.zero_grad(); ld.backward(); od.step()  # noqa: E702
        pf = d(a, fake)
        lg = bce(pf, torch.ones_like(pf)) + 100 * l1(fake, b)
        og.zero_grad(); lg.backward(); og.step()  # noqa: E702
        if step % 500 == 0:
            log(f"step {step} D {ld.item():.3f} G {lg.item():.3f}")
    return g.eval()


@torch.no_grad()
def degrade(g: Generator, clean: np.ndarray, device: str = "cuda") -> np.ndarray:
    """Whole page, tile by tile (pads to a multiple of TILE, crops back)."""
    h, w = clean.shape
    ph, pw = -h % TILE, -w % TILE
    pad = np.pad(clean, ((0, ph), (0, pw)), constant_values=255)
    out = np.empty_like(pad)
    for y in range(0, pad.shape[0], TILE):
        for x in range(0, pad.shape[1], TILE):
            t = _to_t(pad[y:y + TILE, x:x + TILE])[None, None].to(device)
            out[y:y + TILE, x:x + TILE] = ((g(t)[0, 0].cpu().numpy() + 1) * 127.5).clip(0, 255).astype(np.uint8)
    return out[:h, :w]
