"""Synthetic match-level controls. Image retrieval is evaluated separately."""

from unittest.mock import patch

import numpy as np

from register import automatic
from register.diagnostics import Trace


def fixture(
    seed: int, case: int, *, broad: bool = False
) -> tuple[list[automatic.View], np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    n = (1010, 1430, 1180)[case - 1]
    xy = rng.uniform([0, 0], [640, 360], (n, 2))
    desc = rng.standard_normal((n, 16)).astype(np.float32)
    counts = (
        [9, 14, 18, 12, 22, 27, 17, 11, 26, 28, 29, 21],
        [9, 13, 14, 20, 46, 22, 16, 21, 19, 15, 70, 49],
        [7, 11, 24, 22, 33, 28, 20, 17, 32, 15, 12, 18],
    )[case - 1]
    views = []
    start = 0
    for i, count in enumerate(counts):
        xyz = rng.uniform([-2, -1, 2], [2, 1, 6], (count, 3))
        if case == 2 and i in (4, 10, 11):
            m = {4: 18, 10: 35, 11: 33}[i]
            centre = np.array([390, 180])
            uv = centre + rng.uniform(-1, 1, (m, 2)) * ([174, 115] if broad else [34, 25])
            z = 4 + rng.normal(0, 0.8 if broad else 0.035, (m, 1))
            xyz[:m] = np.c_[(uv - [319.5, 179.5]) * z / 390, z]
            # Depth drift and a locally warped surface make a wrong focal fit competitive.
            xy[start : start + m] = (
                uv + rng.normal(0, 0.8 if broad else 1.7, (m, 2)) + [0.5 * (i - 9), 0.3 * (i - 9)]
            )
        views.append(automatic.View(xyz, desc[start : start + count]))
        start += count
    return views, xy, desc


def run(seed: int, case: int, strategy: automatic.Strategy, *, broad: bool = False) -> Trace:
    views, xy, desc = fixture(seed, case, broad=broad)
    with Trace(30) as trace, patch.object(automatic, "sift", return_value=(xy, desc)):
        automatic.locate(
            views, np.zeros((360, 640), np.uint8), strategy=strategy, check_patches=True
        )
    return trace
