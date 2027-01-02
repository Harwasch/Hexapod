"""Phone motion and link proxies. No range image enters metric_keys."""

import numpy as np
from scipy.spatial.transform import Rotation

import tum


def packets(table, arrival, launch, interpolate=tum.pose_table):
    tick = np.floor((arrival - 0.04 + 1e-6) * 10) / 10
    p, q, ok = interpolate(table, tick)
    prev, _, valid = interpolate(table, tick - 0.1)
    # One-axis gimbal accounts for optical pitch. Remaining roll and heading
    # belong to the airframe. Hand motion outside the stop stays on the body.
    m = q.as_matrix()
    g = np.clip(np.arctan2(-m[:, 1, 2], m[:, 1, 1]), -np.pi / 2, 0.39)
    body = q * Rotation.from_rotvec(np.column_stack((-g, g * 0, g * 0)))
    yaw, pitch, roll = body.as_euler("YXZ").T
    vel = body.inv().apply((p - prev) * 10) * 1.026 + [0.008, -0.004, -0.012]
    height = p[:, 1] - launch + 0.035 + 0.018 * np.sin(tick * 0.21)
    result = np.column_stack(
        (
            tick + 0.04,
            np.round(vel, 1),
            np.round(height, 1),
            pitch + 0.01,
            -yaw + 0.43 + 0.0008 * tick,
            roll,
            g + 0.009,
        )
    )
    result[~(valid & ok), 1:] = np.nan
    return result


def drift(t, p, q):
    rng = np.random.default_rng(20270101)
    # AR increments per half second, accumulated back from the last scan view.
    step = rng.normal(size=(len(t), 4)) * np.sqrt(
        np.diff(t, append=t[-1])[:, None] / 0.5
    )
    walk = step[::-1].cumsum(axis=0)[::-1]
    offset = 0.01 * walk[:, :3]
    angle = Rotation.from_euler("y", walk[:, 3:4] * 0.2, degrees=True)
    return p[-1] + (p - p[-1]) * 1.02 + offset, angle * q


def metric_keys(images, k, t, p, q, measured=False, provenance=None):
    import aerial

    if not measured:
        p, q = drift(t, p, q)
    # Overlapping nearby pairs across the scan. Triangulate each track using
    # the observed poses, then merge the sparse returns per reference picture.
    depths = [np.zeros_like(a, dtype=np.float32) for a in images]
    if provenance is not None:
        provenance.extend(np.full(a.shape, -1, np.int16) for a in images)
    for j in range(1, len(images)):
        first = max(0, j - 7)
        ids = np.arange(first, j + 1)
        ids = ids[t[j] - t[ids] < 2.1]
        partners = (
            np.full(images[j].shape, -1, np.int16) if provenance is not None else None
        )
        keys = aerial.metric([images[i] for i in ids], k, p[ids], q[ids], partners)
        for i, _, _, d in keys:
            mask = d > 0
            depths[ids[i]][mask] = d[mask]
            if provenance is not None:
                provenance[ids[i]][mask] = j if i != -1 else ids[partners[mask]]
    return [(j, p[j], q[j], d) for j, d in enumerate(depths)]


def split(t, whole):
    scan = np.unique(tum.nearest(t, np.arange(1.15, 2.91, 0.25)))
    scan = scan[t[scan] < 3]
    test = np.flatnonzero(t >= 3.05)
    if whole:
        # A pair every four seconds travels the route. Leave a guard band on
        # both sides of every key, including at the end of the recording.
        targets = np.arange(3.4, t[-1] - 0.3, 4.0)
        more = tum.nearest(t, np.sort(np.r_[targets, targets + 0.3]))
        scan = np.unique(np.r_[scan, more])
        test = test[np.abs(t[test] - t[scan[tum.nearest(t[scan], t[test])]]) >= 0.25]
    if np.intersect1d(scan, test).size:
        raise ValueError("flight/scan overlap")
    return scan, test
