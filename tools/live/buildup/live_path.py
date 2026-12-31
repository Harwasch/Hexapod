"""A phone's path put right while it scans, from its LiDAR.

The phone's own steps can be short by 5 to 40 %, by a different amount in each part of a scan,
so the same wall lands in two places. `tools/pipeline/true_path.py` repairs that once a scan
has ended; this is its causal, cheap counterpart for the live view:

1. the factor its recent steps need, from LiDAR frames a little way apart;
2. each camera then laid on the surfaces already placed, near ones and those seen before, so
   that coming back to a wall lands on it.

A camera, once placed, never moves again: the live view only ever adds. The phone's turning is
good, but over a scan its heading creeps; the second step takes that creep out too. Without LiDAR nothing changes: a phone's pictures alone can't tell a short
path from a small room."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
import numpy.typing as npt

F64 = npt.NDArray[np.float64]

#: A camera is kept to compare with once the phone has moved or turned this much.
KEEP_M, KEEP_COS = 0.08, np.cos(np.radians(10))
#: Cameras this near and facing alike see the same surfaces.
FAR_M, FACING = 1.5, 0.6
#: Kept cameras compared with each new one: the latest, the best placed from before, and the
#: best placed from at least `LONG_AGO` kept cameras back. Without the last, a phone that comes
#: back to a wall is held only to its last few seconds, and lands beside the first look.
LATEST, EARLIER, OLDEST, LONG_AGO = 3, 2, 4, 15
MOST_KEPT = 400
#: Pixels compared per pair, at most, and at least.
POINTS, FEWEST = 400, 50
#: How far apart two surfaces may be and still be the same one, by turn.
REACH = (0.25, 0.12, 0.06)
#: One LiDAR comparison's error, and how many neighbouring pixels err together.
SIGMA_M, ALIKE = 0.012, 25.0
#: The error a whole LiDAR frame shares, which more of its pixels do not average away: metres
#: for its place, and between two frames for the distance walked from one to the other.
SHARED_M, APART_M = 0.01, 0.02
#: Metres to walk before the same pair of frames says something new about the factor.
NEW_M = 0.05
#: The factor against 1, and the walked metres after which old evidence counts half.
LOOSE, HALF_M = 0.3, 0.3
LEAST, MOST = 0.6, 1.9
#: How well a corrected step is known: metres, and a share of its length.
STEP_M, STEP_SHARE = 0.002, 0.03
#: And its own turn: radians, and a share of what it turned.
TURN_RAD, TURN_SHARE = np.radians(0.1), 0.015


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


def compare(new: Seen, centre: F64, old: Seen, reach: float) -> tuple[F64, F64, F64] | None:
    """Normals of `old`'s surfaces, how far `new`'s points stand in front of them, and those
    points seen from `new`'s camera, all along the world's axes."""
    pick = new.good.ravel().nonzero()[0]
    pick = pick[:: max(1, len(pick) // POINTS)]
    arm = new.points.reshape(-1, 3)[pick] @ new.turn.T
    p = arm + centre
    n = new.normals.reshape(-1, 3)[pick] @ new.turn.T
    q = (p - old.centre) @ old.turn
    front = q[:, 2] > 0.1
    n, q, arm = n[front], q[front], arm[front]
    u = np.floor(q[:, 0] / q[:, 2] * old.lens[0] + old.lens[2]).astype(int)
    v = np.floor(q[:, 1] / q[:, 2] * old.lens[1] + old.lens[3]).astype(int)
    height, width = old.good.shape
    on = (u >= 0) & (v >= 0) & (u < width) & (v < height)
    on[on] = old.good[v[on], u[on]]
    n, q, arm, u, v = n[on], q[on], arm[on], u[on], v[on]
    normal = old.normals[v, u]
    off = ((q - old.points[v, u]) * normal).sum(1)
    normal = normal @ old.turn.T
    near = (np.abs(off) < reach) & ((n * normal).sum(1) > 0.7)
    if np.count_nonzero(near) < FEWEST:
        return None
    return normal[near], off[near], arm[near]


def _turned(by: F64) -> F64:
    """The rotation of a small turn `by`, radians about each axis."""
    angle = float(np.linalg.norm(by))
    if angle < 1e-12:
        return np.eye(3)
    x, y, z = by / angle
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.asarray(np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * k @ k)


def _weight(off: F64, reach: float) -> F64:
    return np.asarray((1 - (off / reach) ** 2) ** 2 / (SIGMA_M**2 * ALIKE))


class LivePath:
    """Feed every LiDAR frame in order to `add`; `place` moves any pose in between."""

    def __init__(self) -> None:
        self.kept: list[Seen] = []
        self.told: F64 | None = None
        self.turn = np.eye(3)
        self.centre = np.zeros(3)
        #: How far the phone's world has turned against the true one by now.
        self.swing = np.eye(3)
        self.evidence = self.start = 1 / LOOSE**2
        self.sum = self.start

    @property
    def factor(self) -> float:
        return float(np.clip(self.sum / self.evidence, LEAST, MOST))

    def place(self, turn: F64, told: F64) -> tuple[F64, F64]:
        """The true turn and place of a camera the phone puts at `turn`, `told`."""
        if self.told is None:
            return turn.copy(), told.copy()
        step = self.swing @ (told - self.told)
        return self.swing @ turn, np.asarray(self.centre + self.factor * step)

    def add(
        self, depth: npt.NDArray[np.float32], lens: F64, turn: F64, told: F64
    ) -> tuple[F64, F64]:
        """`place` for a frame with LiDAR, which it learns from. `turn` is camera to world with
        z forward; `lens` is fx, fy, cx, cy of `depth`."""
        if self.told is None:
            self.centre, self.told, self.turn = told.copy(), told.copy(), turn.copy()
        points, normals, good = surface(depth, lens)
        walked = float(np.linalg.norm(told - self.told))
        turned = float(np.arccos(np.clip((np.trace(self.turn.T @ turn) - 1) / 2, -1, 1)))
        now, guess = self.place(turn, told)
        frame = Seen(points, normals, good, lens, now, told, guess)
        others = self._others(guess, now)
        self._learn(frame, others[:LATEST], walked)
        by, centre = self._settle(
            frame, self.place(turn, told)[1], others, walked * self.factor, turned
        )
        self.swing, now = by @ self.swing, by @ now
        self.told, self.turn, self.centre = told.copy(), turn.copy(), centre
        last = self.kept[-1] if self.kept else None
        if (
            last is None
            or np.linalg.norm(centre - last.centre) > KEEP_M
            or now[:, 2] @ last.turn[:, 2] < KEEP_COS
        ):
            self.kept.append(Seen(points, normals, good, lens, now, told, centre))
            # Old and new both stay: thin out the middle of the list, never its ends.
            if len(self.kept) > MOST_KEPT:
                del self.kept[1:-LATEST:2]
        return now, centre

    def _others(self, centre: F64, turn: F64) -> list[Seen]:
        """The latest kept cameras, then earlier ones that look at the same place."""
        latest = self.kept[-LATEST:]
        before = self.kept[:-LATEST]
        if not before:
            return latest
        apart = np.linalg.norm(np.array([s.centre for s in before]) - centre, axis=1)
        alike = np.array([s.turn[:, 2] for s in before]) @ turn[:, 2]
        score = np.where((apart < FAR_M) & (alike > FACING), alike - apart / FAR_M, -np.inf)
        best = [int(i) for i in np.argsort(-score) if np.isfinite(score[i])]
        old = [i for i in best if i < len(self.kept) - LONG_AGO][:OLDEST]
        near = [i for i in best if i not in old][:EARLIER]
        return latest + [before[i] for i in near + old]

    def _learn(self, frame: Seen, others: list[Seen], walked: float) -> None:
        """The factor, from the latest cameras: how much further apart than told they stand."""
        fade = 0.5 ** (walked / HALF_M)
        self.evidence = self.start + (self.evidence - self.start) * fade
        self.sum = self.start + (self.sum - self.start) * fade
        for old in others:
            step = self.swing @ (frame.told - old.told)
            if np.linalg.norm(step) < 0.03:
                continue
            factor, evidence, add = self.factor, 0.0, 0.0
            for reach in REACH[:2]:
                found = compare(frame, old.centre + factor * step, old, reach)
                if found is None:
                    evidence = add = 0.0
                    break
                normal, off, _ = found
                lever = normal @ step
                weight = _weight(off, reach)
                evidence = float((weight * lever**2).sum())
                add = float((weight * lever * (lever * factor - off)).sum())
                factor = float(np.clip((self.sum + add) / (self.evidence + evidence), LEAST, MOST))
            # Two frames can be no surer than what each shares, and a phone held still keeps
            # asking the same pair.
            surest = float(step @ step) / APART_M**2
            share = min(1.0, walked / NEW_M) * surest / (surest + evidence)
            self.evidence += share * evidence
            self.sum += share * add

    def _settle(
        self, frame: Seen, guess: F64, others: list[Seen], walked: float, turned: float
    ) -> tuple[F64, F64]:
        """A small turn and a place that lay `frame` on the others' surfaces."""
        centre, by, turn = guess, np.zeros(3), frame.turn
        sure = np.diag(
            [1 / (STEP_M + STEP_SHARE * walked) ** 2] * 3
            + [1 / (TURN_RAD + TURN_SHARE * turned) ** 2] * 3
        )
        for reach in (*REACH[1:], REACH[-1]):
            left, right = np.zeros((6, 6)), np.zeros(6)
            moved = replace(frame, turn=_turned(by) @ turn)
            for old in others:
                found = compare(moved, centre, old, reach)
                if found is None:
                    continue
                normal, off, arm = found
                lever = np.hstack([normal, np.cross(arm, normal)])
                weight = _weight(off, reach)[:, None]
                left += (lever * weight).T @ lever
                right -= (lever * weight * off[:, None]).sum(0)
            # An unknown shift the whole frame shares, taken out of what its pixels say.
            shift = np.linalg.solve(left[:3, :3] + np.eye(3) / SHARED_M**2, np.eye(3))
            taken = left[:, :3] @ shift
            left, right = left - taken @ left[:3], right - taken @ right[:3]
            left += sure
            right -= sure @ np.concatenate([centre - guess, by])
            change = np.linalg.solve(left, right)
            centre, by = centre + change[:3], by + change[3:]
        return _turned(by), centre
