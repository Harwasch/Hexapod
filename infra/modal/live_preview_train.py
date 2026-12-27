"""Short, fixed-pose RGB fit in the v18 trainer environment. No densification."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np


def train(batch: Any, rasterize: Any, device: str, steps: int = 24) -> dict[str, np.ndarray]:
    import torch

    from block_trainer import ring_rasterization

    def tensor(key: str) -> Any:
        return torch.as_tensor(batch[key], device=device, dtype=torch.float32)

    if "ring_means" in batch:
        # Reuse the pipeline's frozen-neighbour patch. Never export or optimise the ring.
        ring = {key[5:]: batch[key] for key in batch if key.startswith("ring_")}
        rasterize = ring_rasterization(rasterize, ring)
    seed = tensor("means")
    means = seed.clone().requires_grad_()
    scales = tensor("scales").log().requires_grad_()
    color = tensor("rgb").requires_grad_()
    opacity = tensor("opacity").logit().requires_grad_()
    quats = torch.zeros((len(seed), 4), device=device)
    quats[:, 0] = 1  # gsplat wxyz
    views, ks = tensor("views"), tensor("ks")
    targets = tensor("targets") / 255
    valid = tensor("valid")
    height, width = targets.shape[1:3]
    optimizer = torch.optim.Adam(
        [
            {"params": [means], "lr": 0.0005},
            {"params": [scales, opacity], "lr": 0.015},
            {"params": [color], "lr": 0.01},
        ]
    )

    def loss(i: int) -> Any:
        image, _, _ = rasterize(
            means=means,
            scales=scales.exp(),
            opacities=opacity.sigmoid(),
            quats=quats,
            colors=color.clamp(0, 1),
            viewmats=views[i : i + 1],
            Ks=ks[i : i + 1],
            width=width,
            height=height,
            packed=False,
            rasterize_mode="antialiased",
        )
        return ((image[0] - targets[i]).abs().mean(-1) * valid[i]).sum() / valid[i].sum().clamp_min(
            1
        )

    def score() -> float:
        with torch.no_grad():
            return float(torch.stack([loss(i) for i in range(len(views))]).mean())

    before = score()
    for step in range(steps):
        optimizer.zero_grad(set_to_none=True)
        objective = loss(step % len(views)) + 10 * (means - seed).square().mean()
        objective.backward()
        optimizer.step()
    after = score()
    return {
        "means": means.detach().cpu().numpy(),
        "rgb": color.detach().clamp(0, 1).cpu().numpy(),
        "scales": scales.detach().exp().cpu().numpy(),
        "opacity": opacity.detach().sigmoid().cpu().numpy(),
        "loss": np.array([before, after]),
    }


if __name__ == "__main__":
    sys.path.insert(0, "/opt/pipeline")
    from gsplat.rendering import rasterization

    with np.load(Path(sys.argv[1]), allow_pickle=False) as inputs:
        np.savez(Path(sys.argv[2]), **train(inputs, rasterization, "cuda"))
