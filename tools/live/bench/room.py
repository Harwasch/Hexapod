"""A tiny analytic RGB-D fixture. All coordinates are invented, in metres."""

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

K = (0.72, 0.96, 0.5, 0.5)
POSE = (0, 0, 0, 0, 0, 0, 1)


def room(t: float, width: int = 80, table: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Ray/box intersection, no rasterization or fusion code in the oracle."""
    height = width * 3 // 4
    rotation = Rotation.from_euler("y", -0.15 * t)
    eye = np.array([0.35 * t, 0.08 * t, 0.0])
    y, x = np.mgrid[:height, :width]
    rays = (
        np.stack(
            [
                ((x + 0.5) / width - K[2]) / K[0],
                (K[3] - (y + 0.5) / height) / K[1],
                -np.ones_like(x),
            ],
            axis=-1,
        )
        @ rotation.as_matrix().T
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        a = ([-1.4, -1, -2.5] - eye) / rays
        b = ([1.4, 1.1, 1] - eye) / rays
        z = np.maximum(a, b).min(axis=2)
        points = eye + z[..., None] * rays
        window = (
            (points[..., 2] < -2.49)
            & (abs(points[..., 0] - 0.55) < 0.34)
            & (abs(points[..., 1] - 0.42) < 0.35)
        )
        z[window] = np.inf
        if table:
            # A slab and two legs in front of the wall.
            for left, right, bottom, top in [
                (-0.65, 0.4, -0.38, -0.24),
                (-0.6, -0.51, -1, -0.38),
                (0.26, 0.35, -1, -0.38),
            ]:
                a = ([left, bottom, -1.85] - eye) / rays
                b = ([right, top, -1.17] - eye) / rays
                near = np.minimum(a, b).max(axis=2)
                far = np.maximum(a, b).min(axis=2)
                z = np.where((near > 0) & (near < far), np.minimum(z, near), z)
    return np.r_[eye, rotation.as_quat()], np.where(np.isfinite(z), z * 1000, 0).round().astype(
        np.uint16
    )
