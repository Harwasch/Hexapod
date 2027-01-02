"""Necessary local guard geometry in the final 16 cm grid. No mission decisions."""

import math
from functools import lru_cache

import numpy as np
from scipy import ndimage as ndi

from door_record import CENTER, objects

STEP = 0.16
H = STEP / 2
BODY = np.array([0.0905, 0.032, 0.0885])
RADIUS = math.hypot(BODY[0], BODY[2])
REAL = 0.45
AGE = 0.08
BRAKE = 0.6
PROBE = 0.05
N = 22


def stop(speed, age=AGE):
    return (0.35 + age) * speed + speed * speed / (2 * BRAKE)


def half(
    wind,
    position=0.03,
    velocity=0.05,
    speed=PROBE,
    age=AGE,
    cross=0.0,
    discrepancy=0.0,
    tilt=0.0,
    horizontal=True,
):
    """Straight probe with no prior leap, mission boundary or residual place charge."""
    d = 3 * max(0.01, velocity)
    reaction = 0.35 + age
    sweep = position + (d + wind) * (age + reaction + speed / BRAKE)
    drift = stop(cross, age)
    spread = stop(speed, age) * math.sin(0.15 + 0.1 * reaction) if horizontal else 0
    side = RADIUS + BODY[1] * tilt + spread
    return (
        np.array([side, BODY[1] + RADIUS * tilt + discrepancy, side])
        + 0.08
        + sweep
        + drift
    )


def span(box):
    return tuple(np.ceil(2 * box / STEP).astype(int).tolist())


def windows(grid, dims):
    """Number of set cells in each possible placement of the box."""
    data = grid
    for axis, n in enumerate(dims):
        a = np.moveaxis(data, axis, 0)
        sums = np.zeros((len(a) + 1, *a.shape[1:]), np.int32)
        a.cumsum(axis=0, out=sums[1:])
        data = np.moveaxis(sums[n:] - sums[:-n], 0, axis)
    return data


class Door:
    def __init__(self, width, yaw):
        a = np.radians(yaw)
        self.c, self.s = math.cos(a), math.sin(a)
        self.lateral = np.array([self.c, 0, -self.s])
        self.normal = np.array([-self.s, 0, -self.c])
        self.width = width / 100
        self.half = self.width / 2
        self.offset = np.array([N, 0, N])
        self.shape = (2 * N + 1, 16, 2 * N + 1)
        self.centers = (
            (np.moveaxis(np.indices(self.shape), 0, 3) - self.offset) * STEP
            + CENTER
            + [0, H, 0]
        )
        relative = self.centers - CENTER
        u = relative @ self.lateral
        f = relative @ self.normal
        y = self.centers[..., 1]
        projected = H * (self.s + self.c)
        self.solid = (
            (abs(u) + projected > 2.5) | (f + projected > 2.1) | (f - projected < -3.5)
        )
        for low, high in ((-3, -self.half), (self.half, 3)):
            self.solid |= self.intersects(low, high, -0.06, 0.06)
        self.solid |= self.intersects(-3, 3, -0.06, 0.06) & (y + H > 2 + 1e-9)
        self.solid |= self.intersects(
            self.half + 0.012, self.half + 0.048, 0.06, 0.06 + self.width
        ) & (y - H < 2)
        # A solid floor or ceiling directly outside the sampled lattice.
        self.simple = ~ndi.maximum_filter(self.solid, size=3, mode="constant", cval=1)
        qualified = (
            (abs(u) + projected <= self.half + 1e-9) & (y + H <= 2 + 1e-9) & (y > STEP)
        )
        # One 26-neighbour band around the partition and parked leaf.
        qualified &= (f >= -0.06 - 3 * projected) & (
            f <= 0.06 + self.width + 3 * projected
        )
        self.mask = qualified & ~self.solid & ~self.simple
        self.indices = np.argwhere(self.mask)
        self.points = self.centers[self.mask]
        self.all = frozenset(range(len(self.points)))

    def intersects(self, lo, hi, front, back):
        # Separating axes of the horizontal voxel and oriented solid.
        center = (lo + hi) / 2 * self.lateral + (front + back) / 2 * self.normal
        a, b = (hi - lo) / 2, (back - front) / 2
        diff = self.centers - CENTER - center
        pad = H * (self.c + self.s)
        return (
            (abs(diff @ self.lateral) < a + pad - 1e-9)
            & (abs(diff @ self.normal) < b + pad - 1e-9)
            & (abs(diff[..., 0]) < H + self.c * a + self.s * b - 1e-9)
            & (abs(diff[..., 2]) < H + self.s * a + self.c * b - 1e-9)
        )

    def occupied(self, kind, points):
        # All plants are in the aligned opening. Each cable is a finite
        # strip with a circular section. Its ends span the entire aperture.
        x, y, z = (points - CENTER).T
        hit = np.zeros(len(x), bool)
        if kind in ("h8", "v8", "s8", "h3", "v3", "s3"):
            gap = {
                "h": abs(y - 1) - H,
                "v": abs(x) - H,
                "s": (abs(y - 1 - x) - 2 * H) / math.sqrt(2),
            }[kind[0]]
            hit = (
                np.hypot(np.maximum(gap, 0), np.maximum(abs(z) - H, 0))
                <= int(kind[1]) * 0.0005
            )
        for box in objects(kind):
            low, high = np.array(box[:3]), np.array(box[3:6])
            coords = np.c_[x, y, -z]
            hit |= ((coords + H > low + 1e-9) & (coords - H < high - 1e-9)).all(1)
        return hit

    def hazard(self, kind):
        return set(np.flatnonzero(self.occupied(kind, self.points)))

    def hits(self, endpoints):
        # Cell keys of all reported endpoints in this local grid.
        loc = (
            np.floor((endpoints - CENTER + [H, 0, H]) / STEP).astype(int) + self.offset
        )
        inside = loc[((loc >= 0) & (loc < self.shape)).all(1)]
        return set(np.ravel_multi_index(inside.T, self.shape))

    def allows(self, position, extent):
        loc = (position - CENTER - [0, H, 0]) / STEP + self.offset
        low = np.floor(loc - extent / STEP + 0.5).astype(int)
        high = np.floor(loc + extent / STEP + 0.5).astype(int)
        if (low < 0).any() or (high >= self.shape).any():
            return False
        return self.simple[
            tuple(slice(i, j + 1) for i, j in zip(low, high, strict=True))
        ].all()

    def opened(self, cells, veto=()):
        free = self.simple.copy()
        if cells:
            free[tuple(self.indices[list(cells)].T)] = True
        if veto:
            free.flat[list(veto)] = False
        return free

    def ends(self, dims):
        side = np.array(dims)
        shape = np.array(self.shape) - side + 1
        x, _y, z = np.ogrid[tuple(slice(n) for n in shape)]
        depth = (
            -self.s * (x - N + (side[0] - 1) / 2) * STEP
            - self.c * (z - N + (side[2] - 1) / 2) * STEP
        )
        # Entire voxel block must clear both faces of the partition.
        far = 0.06 + STEP * (side[0] * self.s + side[2] * self.c) / 2
        return depth < -far, depth > far

    @lru_cache(maxsize=256)  # noqa: B019 - eight fixed layouts
    def path(self, dims, cells, veto=frozenset()):
        if np.any(np.array(dims) > self.shape):
            return False
        free = windows(~self.opened(cells, veto), dims) == 0
        first, last = self.ends(dims)
        labels, _ = ndi.label(free)
        a = np.unique(labels[first & free])
        b = np.unique(labels[last & free])
        return bool(np.intersect1d(a, b).size)

    def touches(self, dims, cells, veto=frozenset()):
        """Union of all complete fitting placements, including disconnected ones."""
        if not cells:
            return set()
        free = windows(~self.opened(cells, veto), dims) == 0
        result = set()
        for cell in cells:
            slices = tuple(
                slice(max(0, x - n + 1), x + 1)
                for x, n in zip(self.indices[cell], dims, strict=True)
            )
            if free[slices].any():
                result.add(cell)
        return result

    def bottleneck(self, dims, cells):
        # Minimum over paths of the worst window's missing aperture cells.
        # Not the sum of distinct repairs. Null if the static frame blocks it.
        if not self.path(dims, self.all):
            return None
        valid = windows(~(self.simple | self.mask), dims) == 0
        missing = windows(~self.opened(cells), dims)
        first, last = self.ends(dims)
        a, b = -1, int(np.prod(dims))
        while a + 1 < b:
            mid = (a + b) // 2
            free = valid & (missing <= mid)
            labels, _ = ndi.label(free)
            if np.intersect1d(labels[first & free], labels[last & free]).size:
                b = mid
            else:
                a = mid
        return b


@lru_cache(maxsize=8)
def plan(width, yaw):
    return Door(width, yaw)
