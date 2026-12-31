"""One corrected path per phone, for its surface and its photos alike.

`live_path.py` places the LiDAR frames. A photo is taken between two of them, so it stands
between where both put it: on any other path it would slide off the surface it shows."""

from __future__ import annotations

import json
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.live_path import LivePath

#: A pose looks along -z with y up. `LivePath` looks along +z with y down.
FLIP = np.diag([1.0, -1.0, -1.0])
#: Corrections kept for photos that come late, about a minute at 5 a second.
KEPT = 300


@dataclass(frozen=True)
class Mark:
    """What one LiDAR frame said about the path."""

    ms: int
    told: np.ndarray
    centre: np.ndarray
    swing: np.ndarray
    factor: float

    def place(self, told: np.ndarray) -> np.ndarray:
        return np.asarray(self.centre + self.factor * (self.swing @ (told - self.told)))

    def message(self, sensor: str) -> bytes:
        """`path.v1`: a viewer moves the phone's own poses as `place` does."""
        swing = Rotation.from_matrix(self.swing).as_quat()
        body = {
            "sensor": sensor,
            "ms": self.ms,
            "told": self.told.round(5).tolist(),
            "centre": self.centre.round(5).tolist(),
            "swing": swing.round(6).tolist(),
            "factor": round(self.factor, 5),
        }
        return json.dumps(body, separators=(",", ":")).encode()

    @classmethod
    def read(cls, data: bytes) -> tuple[str, Mark]:
        """The sensor and mark of a `message`. ValueError, KeyError or TypeError if unsound."""
        m = json.loads(data)
        told, centre, swing = (np.asarray(m[k], float) for k in ("told", "centre", "swing"))
        factor = float(m["factor"])
        if (
            not isinstance(m["sensor"], str)
            or (told.shape, centre.shape, swing.shape) != ((3,), (3,), (4,))
            or not np.isfinite([*told, *centre, *swing]).all()
            or abs(np.linalg.norm(swing) - 1) > 0.01
            or not 0.5 < factor < 2
        ):
            raise ValueError("unsound path mark")
        turn = Rotation.from_quat(swing).as_matrix()
        return m["sensor"], cls(int(m["ms"]), told, centre, turn, factor)


def corrected(marks: Sequence[Mark], stamp: int, pose: np.ndarray) -> np.ndarray:
    """A phone's own pose at any moment of its scan, moved onto the path of `marks`."""
    if not marks:
        return pose
    after = bisect_left(marks, stamp, key=lambda m: m.ms)
    a, b = marks[max(0, after - 1)], marks[min(after, len(marks) - 1)]
    t = (stamp - a.ms) / (b.ms - a.ms) if a is not b else 0.0
    centre = (1 - t) * a.place(pose[:3]) + t * b.place(pose[:3])
    apart = Rotation.from_matrix(b.swing @ a.swing.T)
    swing = Rotation.from_rotvec(t * apart.as_rotvec()) * Rotation.from_matrix(a.swing)
    return np.concatenate((centre, (swing * Rotation.from_quat(pose[3:])).as_quat()))


@dataclass
class Track:
    path: LivePath = field(default_factory=LivePath)
    # Replaced, never changed: the fusion thread writes it while the loop reads.
    marks: tuple[Mark, ...] = ()

    def add(
        self,
        stamp: int,
        pose: np.ndarray,
        k: np.ndarray,
        depth: np.ndarray,
        sure: np.ndarray | None = None,
    ) -> np.ndarray:
        """The corrected pose of a LiDAR frame, which the path learns from. `depth` in mm."""
        if self.marks and stamp <= self.marks[-1].ms:
            return self.place(stamp, pose)  # Out of turn: it can't be the next step.
        height, width = depth.shape
        metres = np.asarray(np.where(sure, depth, 0) if sure is not None else depth, np.float32)
        turn = Rotation.from_quat(pose[3:]).as_matrix() @ FLIP
        self.path.add(metres / np.float32(1000), k * [width, height, width, height], turn, pose[:3])
        mark = Mark(
            stamp, pose[:3].copy(), self.path.centre, self.path.swing.copy(), self.path.factor
        )
        self.marks = (*self.marks[1 - KEPT :], mark)
        return self.place(stamp, pose)

    def place(self, stamp: int, pose: np.ndarray) -> np.ndarray:
        """The corrected pose of any moment of this scan."""
        return corrected(self.marks, stamp, pose)
