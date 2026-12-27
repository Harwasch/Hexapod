"""Photometric improvement of a private photo-mesh generation."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

import model_scan
from contracts import StageContext


def weights(root: Path) -> None:
    """Soft priors for TextureMesh's visible-face gradient and incidence score.

    A soft bound keeps sole-coverage views eligible even on featureless walls.
    Sidecars are local to this call. The image patch reads one per view.
    """
    views = json.loads((root / "quality.json").read_text())
    median = max(float(np.median([v["sharpness"] for v in views.values()])), 1e-6)
    for name, view in views.items():
        weight = np.clip(np.sqrt(view["sharpness"] / median), 0.5, 2)
        (root / "images" / (name + ".weight")).write_text(str(weight))


def texture(
    ctx: StageContext, mesh: str = "high.ply", scene: str = "dense.mvs", output: str = "atlas.obj"
) -> Path:
    model_scan._progress(ctx, "texture")
    weights(ctx.work_dir)
    ctx.run(
        [
            "TextureMesh",
            scene,
            "-m",
            mesh,
            "-o",
            output,
            "--export-type",
            "obj",
            "--resolution-level",
            "0",
            "--max-texture-size",
            str(ctx.param("max_texture_size", 8192)),
            "--global-seam-leveling",
            "1",
            "--local-seam-leveling",
            "1",
            "--cost-smoothness-ratio",
            "0.25",
            "--max-threads",
            "4",
        ]
    )
    return ctx.work_dir / output


def improve(ctx: StageContext) -> Path:
    if ctx.param("improve") == "texture":
        return texture(ctx)
    raise ValueError("unknown mesh improvement")
