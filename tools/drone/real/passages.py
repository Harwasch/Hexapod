"""Synthetic clearance checks only. No input discovery."""

from collections import deque
from itertools import product

import numpy as np

import air


def connected(opened, zmin, zmax):
    """Four-by-four horizontal box over two identical free height layers."""
    shape = list(product(range(4), repeat=2))
    starts = {
        (x, z)
        for x, _, z in opened
        if all((x + i, 0, z + j) in opened for i, j in shape)
    }
    queue = deque(v for v in starts if v[1] == zmin)
    while queue:
        x, z = queue.popleft()
        if z + 3 == zmax:
            return True
        for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            near = (x + i, z + j)
            if near in starts:
                starts.remove(near)
                queue.append(near)
    return False


def room(width_cm, length, mono, end_to_end=False):
    """Two bays and a constriction. Keep only whole cells in the opening.

    Idealised dense sensor or triangulated views along two tracks at one
    height, repeated in the second layer. Extrude walls vertically.
    """
    width = width_cm // 16
    zmin, zmax = -7, length + 6
    free = set()
    solid = set()
    for x, z in product(range(-4, width + 4), range(zmin - 1, zmax + 2)):
        boundary = x in (-4, width + 3) or z in (zmin - 1, zmax + 1)
        wall = 0 <= z < length and not 0 <= x < width
        (solid if boundary or wall else free).add((x, 0, z))
    near = air.adjacent(free, solid)
    # Camera positions and wall boxes in lattice units. Each exposure
    # looks along the passage, covering a 62 degree horizontal field.
    cameras = np.array(
        list(product([width / 2 - 1, width / 2 + 1], range(zmin + 1, zmax, 2), [-1, 1]))
    )
    corners = np.array([(x, z) for x, _, z in solid])
    support = {}
    for cell in free if mono else near:
        x, _, z = cell
        delta = [x + 0.5, z + 0.5] - cameras[:, :2]
        ok = (delta[:, 1] * cameras[:, 2] > 0) & (
            abs(delta[:, 0]) < 0.6 * abs(delta[:, 1])
        )
        ids = np.flatnonzero(ok)
        d = delta[ids]
        if not len(d):
            continue
        # First intersection with any occupied box along the central ray.
        relative = corners - cameras[ids, None, :2]
        with np.errstate(divide="ignore"):
            first = relative / d[:, None, :]
            second = (relative + 1) / d[:, None, :]
        lo = np.minimum(first, second).max(2)
        hi = np.maximum(first, second).min(2)
        t = np.min(np.where((lo <= hi) & (lo > 0), lo, np.inf), axis=1)
        vec = air.SIZE * np.c_[d[:, 0], np.zeros(len(d)), d[:, 1]]
        # Optimistic interior of a continuous return patch. No sensor holes.
        good, _ = air.qualify(vec, vec * t[:, None], 0.08 if mono else 0.02)
        eligible = [
            (v, (int(i), int(i) + len(cameras)) if mono else None)
            for i, v, g in zip(ids, vec, good, strict=True)
            if g
        ]
        if eligible:
            support[cell] = air.spread(eligible)
    # Require a complete placement in each bay, just outside the throat.
    # Optionally also require reaching within one cell of each back wall.
    start, stop = (zmin + 1, zmax - 1) if end_to_end else (-4, length + 3)
    return {
        name: int(connected(opened, start, stop))
        for name, opened, _, _ in air.policies(free, near, mono, support)
    }
