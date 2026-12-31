"""A phone's path put right while it scans, from its LiDAR.

The phone's own steps can be short by 5 to 40 %, by a different amount in each part of a scan,
so the same wall lands in two places. `tools/pipeline/true_path.py` repairs that once a scan
has ended; this is its causal, cheap counterpart for the live view:

1. the factor its recent steps need, from LiDAR frames a little way apart;
2. each camera then laid on the surfaces already placed, near ones and those seen before, so
   that coming back to a wall lands on it.

A camera, once placed, never moves again: the live view only ever adds. The phone's turning is
good and is kept. Without LiDAR nothing changes: a phone's pictures alone can't tell a short
path from a small room."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

F64 = npt.NDArray[np.float64]

#: A camera is kept to compare with once the phone has moved or turned this much.
KEEP_M, KEEP_COS = 0.08, np.cos(np.radians(10))
#: Cameras this near and facing alike see the same surfaces.
FAR_M, FACING = 1.5, 0.6
#: Kept cameras compared with each new one: the latest, and the best placed from before.
LATEST, EARLIER = 3, 3
MOST_KEPT = 400
#: Pixels compared per pair, at most, and at least.
POINTS, FEWEST = 400, 50
#: How far apart two surfaces may be and still be the same one, by turn.
REACH = (0.25, 0.12, 0.06)
#: One LiDAR comparison's error, and how many neighbouring pixels err together.
SIGMA_M, ALIKE = 0.012, 25.0
#: The factor against 1, and the walked metres after which old evidence counts half.
LOOSE, HALF_M = 0.3, 0.3
LEAST, MOST = 0.6, 1.9
#: How well a corrected step is known: metres, and a share of its length.
STEP_M, STEP_SHARE = 0.002, 0.03


@dataclass(frozen=True)
class Seen:
    """One LiDAR frame, as its camera placed it. `turn` is camera to world, z forward."""

    points: F64
    normals: F64
    good: npt.NDArray[np.bool_]
    lens: F64
    turn: F64
    told: F64
    centre: F64


def surface(depth: npt.NDArray[np.float32], lens: F64) -> tuple[F64, F64, npt.NDArray[np.bool_]]:
    """Points, unit normals and which of them hold; `depth` in metres, 0 where unsure."""
    height, width = depth.shape
    x, y = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    z = depth.astype(np.float64)
    points = np.dstack([(x - lens[2]) / lens[0] * z, (y - lens[3]) / lens[1] * z, z])
    across = np.roll(points, -2, 1) - np.roll(points, 2, 1)
    down = np.roll(points, -2, 0) - np.roll(points, 2, 0)
    normals = np.cross(across, down)
    length = np.linalg.norm(normals, axis=2)
    good = (z > 0) & (length > 0)
    for axis in (0, 1):
        for by in (-2, 2):
            near = np.roll(z, by, axis)
            # Across an edge there is no surface to stand on.
            good &= (near > 0) & (np.abs(near - z) < 0.05 + 0.05 * z)
    good[:2] = good[-2:] = False
    good[:, :2] = good[:, -2:] = False
    return points, normals / np.maximum(length, 1e-12)[..., None], good


def compare(new: Seen, centre: F64, old: Seen, reach: float) -> tuple[F64, F64] | None:
    """Normals of `old`'s surfaces and how far `new`'s points stand in front of them."""
    pick = new.good.ravel().nonzero()[0]
    pick = pick[:: max(1, len(pick) // POINTS)]
    p = new.points.reshape(-1, 3)[pick] @ new.turn.T + centre
    n = new.normals.reshape(-1, 3)[pick] @ new.turn.T
    q = (p - old.centre) @ old.turn
    front = q[:, 2] > 0.1
    n, q = n[front], q[front]
    u = np.floor(q[:, 0] / q[:, 2] * old.lens[0] + old.lens[2]).astype(int)
    v = np.floor(q[:, 1] / q[:, 2] * old.lens[1] + old.lens[3]).astype(int)
    height, width = old.good.shape
    on = (u >= 0) & (v >= 0) & (u < width) & (v < height)
    on[on] = old.good[v[on], u[on]]
    n, q, u, v = n[on], q[on], u[on], v[on]
    normal = old.normals[v, u]
    off = ((q - old.points[v, u]) * normal).sum(1)
    normal = normal @ old.turn.T
    near = (np.abs(off) < reach) & ((n * normal).sum(1) > 0.7)
    if np.count_nonzero(near) < FEWEST:
        return None
    return normal[near], off[near]


def _weight(off: F64, reach: float) -> F64:
    return np.asarray((1 - (off / reach) ** 2) ** 2 / (SIGMA_M**2 * ALIKE))


class LivePath:
    """Feed every LiDAR frame in order to `add`; `place` moves any pose in between."""

    def __init__(self) -> None:
        self.kept: list[Seen] = []
        self.told: F64 | None = None
        self.centre = np.zeros(3)
        self.evidence = self.start = 1 / LOOSE**2
        self.sum = self.start
        self.compared = 0

    @property
    def factor(self) -> float:
        return float(np.clip(self.sum / self.evidence, LEAST, MOST))

    def place(self, told: F64) -> F64:
        """Where a camera the phone puts at `told` stands, going on from the last frame."""
        if self.told is None:
            return told.copy()
        return np.asarray(self.centre + self.factor * (told - self.told))

    def add(self, depth: npt.NDArray[np.float32], lens: F64, turn: F64, told: F64) -> F64:
        """The corrected place of this frame's camera. `lens` is fx, fy, cx, cy of `depth`."""
        if self.told is None:
            self.centre = told.copy()
            self.told = told.copy()
        points, normals, good = surface(depth, lens)
        frame = Seen(points, normals, good, lens, turn, told, told)
        walked = float(np.linalg.norm(told - self.told))
        others = self._others(self.place(told), turn)
        self._learn(frame, others[:LATEST], walked)
        guess = self.place(told)
        centre = self._settle(frame, guess, others, walked * self.factor)
        self.told, self.centre = told.copy(), centre
        last = self.kept[-1] if self.kept else None
        if (
            last is None
            or np.linalg.norm(centre - last.centre) > KEEP_M
            or turn[:, 2] @ last.turn[:, 2] < KEEP_COS
        ):
            self.kept.append(Seen(points, normals, good, lens, turn, told, centre))
            # Old and new both stay: thin out the middle of the list, never its ends.
            if len(self.kept) > MOST_KEPT:
                del self.kept[1:-LATEST:2]
        return centre

    def _others(self, centre: F64, turn: F64) -> list[Seen]:
        """The latest kept cameras, then the earlier ones that look at the same place."""
        latest = self.kept[-LATEST:]
        before = self.kept[:-LATEST]
        if not before:
            return latest
        apart = np.linalg.norm(np.array([s.centre for s in before]) - centre, axis=1)
        alike = np.array([s.turn[:, 2] for s in before]) @ turn[:, 2]
        score = np.where((apart < FAR_M) & (alike > FACING), alike - apart / FAR_M, -np.inf)
        best = np.argsort(-score)[:EARLIER]
        return latest + [before[i] for i in best if np.isfinite(score[i])]

    def _learn(self, frame: Seen, others: list[Seen], walked: float) -> None:
        fade = 0.5 ** (walked / HALF_M)
        self.evidence = self.start + (self.evidence - self.start) * fade
        self.sum = self.start + (self.sum - self.start) * fade
        for old in others:
            step = frame.told - old.told
            if np.linalg.norm(step) < 0.03:
                continue
            factor = self.factor
            found = None
            for reach in REACH[:2]:
                found = compare(frame, old.centre + factor * step, old, reach)
                if found is None:
                    break
                normal, off = found
                lever = normal @ step
                weight = _weight(off, reach)
                evidence = float((weight * lever**2).sum())
                add = float((weight * lever * (lever * factor - off)).sum())
                factor = float(np.clip((self.sum + add) / (self.evidence + evidence), LEAST, MOST))
            if found is not None:
                self.evidence += evidence
                self.sum += add
                self.compared += 1

    def _settle(self, frame: Seen, guess: F64, others: list[Seen], walked: float) -> F64:
        centre = guess
        sure = np.eye(3) / (STEP_M + STEP_SHARE * walked) ** 2
        for reach in REACH[1:]:
            left, right = sure.copy(), sure @ (guess - centre)
            for old in others:
                found = compare(frame, centre, old, reach)
                if found is None:
                    continue
                normal, off = found
                weight = _weight(off, reach)[:, None]
                left += (normal * weight).T @ normal
                right -= ((normal * weight) * off[:, None]).sum(0)
            centre = centre + np.linalg.solve(left, right)
        return centre
