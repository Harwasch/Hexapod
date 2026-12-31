"""Display-only projection from measured phone samples into a locked camera."""

import math

import numpy as np
from scipy.spatial.transform import Rotation

K = [0.55, 0.55 * 16 / 9, 0.5, 0.5]


def registered(camera, xyz):
    if (
        len(camera) != 7
        or not np.isfinite(camera).all()
        or abs(math.hypot(*camera[3:]) - 1) > 0.001
        or not np.isfinite(xyz).all()
    ):
        raise ValueError("Invalid camera or cloud")
    w, h = 96, 54
    fx, fy, cx, cy = K
    x, y, z = Rotation.from_quat(camera[3:]).inv().apply(xyz - camera[:3]).T
    keep = (z <= -0.15) & (z >= -10)
    d = -z[keep]
    u = (cx + fx * x[keep] / d) * w
    v = (cy - fy * y[keep] / d) * h
    ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
    depth = np.full((h, w), np.inf)
    np.minimum.at(depth, (v[ok].astype(int), u[ok].astype(int)), d[ok])
    depth[~np.isfinite(depth)] = 0
    return depth


def place_pose(pose, origin):
    """The app opens around the spin, not the parcel's geographic centre."""
    x, y, z, *rotation = pose
    return [x - origin[0], y, z - origin[1], *rotation]


def place_area(area, origin):
    return {
        **area,
        "outline": [[x - origin[0], z - origin[1]] for x, z in area["outline"]],
    }


def receipt_for_survey(receipt, shown, origin):
    # Check in the frame that was displayed. Never round-trip a coordinate
    # through translation and then use a tolerance on a permission.
    if receipt.get("shown") != place_area(shown, origin):
        raise ValueError("Different outline")
    return {**receipt, "shown": shown}
