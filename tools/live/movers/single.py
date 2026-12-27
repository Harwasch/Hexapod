"""One fixed view. Keep only a coarse change reference and anonymous metric tracks."""

from dataclasses import dataclass, field
from math import cos, sin
from uuid import uuid4

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

from change.geometry import Box
from change.view import Camera
from movers.detector import Detection


class Trigger:
    """Compare to the last wake so slow movement accumulates. Bound the settling tail."""

    def __init__(self) -> None:
        self.reference: np.ndarray | None = None
        self.tail = 0

    def wake(self, rgb: np.ndarray) -> bool:
        small = cv2.resize(rgb, (96, 54), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
        changed = self.reference is None
        if self.reference is not None:
            diff = gray.astype(np.int16) - self.reference
            # An auto-exposure step shifts the entire field. Require a coherent
            # local residual after removing that offset, not scattered IR speckle.
            residual = np.abs(diff - int(np.median(diff)))
            mask = (residual > 16).astype(np.uint8)
            changed = bool(cv2.boxFilter(mask, cv2.CV_16U, (4, 4), normalize=False).max() >= 9)
        if changed:
            self.reference = gray
            self.tail = 2
            return True
        if self.tail:
            self.tail -= 1
            return True
        return False


@dataclass(frozen=True)
class Mount:
    # Intrinsics in normalized image-edge coordinates, independent of stream size.
    camera: Camera
    radial: tuple[float, float]

    @classmethod
    def read(cls, cal: dict) -> "Mount | None":
        if cal.get("registration") != "registered" or not cal.get("quality", 0) > 0:
            return None
        fx, fy, cx, cy = cal["intrinsics"]
        pose = tuple(cal["pose"])
        if cal.get("resolution"):
            w, h = cal["resolution"]
            cx, cy = cx + 0.5, cy + 0.5
        else:
            w, h = 2 * cx, 2 * cy
        if min(fx, fy, w, h) <= 0 or not np.linalg.norm(pose[3:]) > 0:
            return None
        k1, k2 = [*(cal.get("distortion") or []), 0.0, 0.0][:2]
        return cls(Camera(pose, (fx / w, fy / h, cx / w, cy / h)), (k1, k2))

    def ray(self, u: float, v: float) -> np.ndarray:
        fx, fy, cx, cy = self.camera.intrinsics
        k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.0]])
        xy = cv2.undistortPoints(
            np.array([[[u, v]]], float), k, np.array([*self.radial, 0.0, 0.0]), P=k
        )
        return self.camera.ray(*xy[0, 0])

    def place(self, d: Detection, surfaces: list[Box]) -> np.ndarray | None:
        eye = np.array(self.camera.pose[:3])
        u = (d.left + d.right) / 2
        foot = self.ray(u, d.bottom)
        head = self.ray(u, d.top)
        fx, fy, _, _ = self.camera.intrinsics
        ratio = (d.bottom - d.top) * fx / ((d.right - d.left) * fy)
        upright = d.kind == "person" and ratio > 1.05
        # A prone body or an animal can rest on a seat or bed. Never turn a
        # wall/front face into a horizontal support.
        allowed = (
            {"floor", "rug"}
            if upright
            else {"floor", "rug", "seat", "chair", "bed", "sofa", "couch"}
        )
        hits = []
        for box in surfaces:
            if box.name not in allowed:
                continue
            level = box.center[1] + box.size[1] / 2
            if level >= eye[1]:
                continue
            distance = (level - eye[1]) / foot[1] if foot[1] < -0.01 else -1.0
            point = eye + distance * foot
            if upright:
                # Test the head height implied by floor contact. For a seat or
                # hidden feet, range from the head is better conditioned unless
                # it lies close to the horizon.
                horizontal = head[[0, 2]]
                scale = np.dot((point - eye)[[0, 2]], horizontal) / max(
                    1e-8, horizontal @ horizontal
                )
                h = eye[1] + head[1] * scale - level
                prior = 1.25 if ratio < 2.35 else 1.72
                hidden = d.bottom >= 0.985 or distance < 0 or h > 2.15 or h < 0.85
                if d.top > 0.01 and abs(head[1]) > 0.06 and (hidden or (prior == 1.25 and h < 1.5)):
                    depth = (level + prior - eye[1]) / head[1]
                    if depth > 0 and (hidden or abs(depth - distance) < 0.8):
                        point = eye + depth * head
                        point[1] = level
                        distance = depth
            x, _, z = point - box.center
            c, s = cos(box.yaw), sin(box.yaw)
            if (
                distance > 0
                and abs(x * c - z * s) <= box.size[0] / 2
                and abs(x * s + z * c) <= box.size[2] / 2
            ):
                hits.append((distance, point))
        return min(hits, key=lambda h: h[0])[1] if hits else None


GAP_MS = 1400


@dataclass(eq=False)
class Target:
    kind: str
    position: np.ndarray
    stamp: int
    evidence: str
    key: str = field(default_factory=lambda: str(uuid4()))
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(3))
    missed: bool = False

    def predict(self, now: int) -> np.ndarray:
        return self.position + self.velocity * min(0.9, (now - self.stamp) / 1000)

    def element(self, now: int) -> dict:
        x, y, z = self.predict(now).tolist()
        r, h = (0.25, 1.8) if self.kind == "person" else (0.35, 0.6)
        return {
            "id": self.key,
            "class": self.kind,
            "pose": [x, y, z, 0, 0, 0, 1],
            "bounds": [x - r, y, z - r, x + r, y + h, z + r],
            "layer": "live",
            "evidenceRefs": [self.evidence],
            "provenance": "predicted" if self.missed else "observed",
        }


class Tracks:
    def __init__(self) -> None:
        self.active: list[Target] = []

    def step(self, stamp: int, evidence: str, measurements: list[tuple[str, np.ndarray]]) -> None:
        # A quiet trigger holds the last observation. Age gaps only once a
        # detector pass actually missed the target. Forget stale velocities.
        self.active = [t for t in self.active if not t.missed or stamp - t.stamp <= GAP_MS]
        costs = np.full((len(self.active), len(measurements)), 1e6)
        for i, t in enumerate(self.active):
            dt = (stamp - t.stamp) / 1000
            if dt > GAP_MS / 1000:
                t.velocity.fill(0)
            for j, (kind, point) in enumerate(measurements):
                dist = np.linalg.norm(t.predict(stamp) - point)
                if t.kind == kind and dist < min(1.45, 0.45 + dt * 1.8):
                    costs[i, j] = dist
            t.missed = True
        rows, cols = linear_sum_assignment(costs)
        taken = set()
        for i, j in zip(rows, cols):
            if costs[i, j] >= 1e6:
                continue
            t = self.active[i]
            point = measurements[j][1]
            dt = (stamp - t.stamp) / 1000
            if 0 < dt <= GAP_MS / 1000:
                t.velocity = 0.35 * t.velocity + 0.65 * (point - t.position) / dt
                t.velocity[1] = 0
            t.position, t.stamp, t.evidence, t.missed = point, stamp, evidence, False
            taken.add(j)
        self.active = [t for t in self.active if not t.missed or stamp - t.stamp <= GAP_MS]
        for j, (kind, point) in enumerate(measurements):
            if j not in taken and len(self.active) < 16:
                self.active.append(Target(kind, point, stamp, evidence))
