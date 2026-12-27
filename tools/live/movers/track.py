"""Ground-contact blobs, cross-view consensus and gated Kalman association."""

from dataclasses import dataclass
from uuid import uuid4

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

from change.view import View
from physics.motion import Motion, Shell


@dataclass
class Blob:
    view: View
    kind: str
    position: np.ndarray
    rect: tuple[int, int, int, int]
    ray: np.ndarray
    clipped_depth: bool = False


def detect(view: View) -> list[Blob]:
    camera = view.frame.camera
    eye = np.array(camera.pose[:3])
    h, w = view.changed.shape
    closed = cv2.morphologyEx(
        view.changed.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)
    )
    stats = cv2.connectedComponentsWithStats(closed)[2]
    result = []
    for left, top, width, height, area in stats[1:]:
        if area < max(30, h * w * 0.0008) or top <= 0 or top + height >= h:
            continue
        u = left + width / 2
        foot = camera.ray(u, top + height - 1)
        if foot[1] >= -0.03:
            continue
        axial = -eye[1] / foot[1]
        # Centre the ground contact behind the front edge of the feet.
        pos = eye + foot * axial
        pos[[0, 2]] += foot[[0, 2]] * 0.12
        head = camera.ray(u, top)
        scale = np.dot((pos - eye)[[0, 2]], head[[0, 2]]) / np.dot(head[[0, 2]], head[[0, 2]])
        tall = eye[1] + head[1] * scale
        wide = width * axial / camera.intrinsics[0]
        if 1.38 < tall < 2.25 and 0.22 < wide < 0.92 and height > 1.45 * width:
            kind = "person"
        elif 0.24 < tall < 0.79 and 0.23 < wide < 1.05 and width > 0.75 * height:
            kind = "pet"
        else:
            continue
        ray = camera.ray(u, top + height * 0.5)
        # A clipped silhouette biases the centre ray toward the image centre.
        # Recover range from the foreground torso instead of triangulating it.
        depth = view.frame.depth
        measured = False
        if depth is not None and kind == "person" and (left == 0 or left + width >= w):
            region = np.s_[top + height // 5 : top + height // 2, left : left + width]
            mm = cv2.resize(depth, (w, h), interpolation=cv2.INTER_NEAREST)[region]
            front = mm[view.nearer[region]]
            if front.size:
                pos = eye + ray * (np.median(front) / 1000 + 0.17)
                measured = True
        result.append(Blob(view, kind, pos[[0, 2]], (left, top, width, height), ray, measured))
    return result


def fuse(views: list[View]) -> list[tuple[str, np.ndarray, list[Blob]]]:
    blobs = [b for v in views for b in detect(v)]
    found = []
    while blobs:

        def cluster(b: Blob, candidates: list[Blob] = blobs) -> list[Blob]:
            near: dict[str, Blob] = {}
            for other in sorted(candidates, key=lambda x: np.linalg.norm(x.position - b.position)):
                if other.kind == b.kind and np.linalg.norm(other.position - b.position) < 0.6:
                    near.setdefault(other.view.frame.sensor, other)
            return list(near.values())

        group = max(map(cluster, blobs), key=len)
        blobs = [b for b in blobs if all(b is not member for member in group)]
        position = np.median([b.position for b in group], axis=0)
        measured = [b.position for b in group if b.clipped_depth]
        if measured:
            position = np.median(measured, axis=0)
        elif len(group) > 1:
            # Minimise perpendicular distance to each silhouette's centre ray.
            projectors = []
            origins = []
            for b in group:
                unit = b.ray / np.linalg.norm(b.ray)
                projectors.append(np.eye(3) - np.outer(unit, unit))
                origins.append(projectors[-1] @ np.array(b.view.frame.camera.pose[:3]))
            if np.linalg.cond(sum(projectors)) < 40:
                centre = np.linalg.solve(np.sum(projectors, 0), np.sum(origins, 0))[[0, 2]]
                if np.linalg.norm(centre - position) < 0.45:
                    position = centre
        found.append((group[0].kind, position, group))
    return found


@dataclass
class Track:
    key: str
    kind: str
    motion: Motion
    evidence: list[str]
    origin: np.ndarray
    confirmed: bool = False

    @property
    def radius(self) -> float:
        return 0.19 if self.kind == "person" else 0.13

    def element(self, ms: int, shell: Shell) -> dict:
        x, z = self.motion.predict(ms, shell, self.radius).tolist()
        r = self.radius
        return {
            "id": self.key,
            "class": self.kind,
            "pose": [x, 0, z, 0, 0, 0, 1],
            "bounds": [x - r, 0, z - r, x + r, 1.8 if self.kind == "person" else 0.5, z + r],
            "layer": "live",
            "evidenceRefs": self.evidence,
            "provenance": "observed" if ms == self.motion.ms else "predicted",
        }


class Tracker:
    def __init__(self) -> None:
        self.tracks: list[Track] = []

    def step(self, views: list[View], ms: int, shell: Shell) -> list[Track]:
        self.tracks = [t for t in self.tracks if 0 <= ms - t.motion.ms <= 900]
        # A rebuilt object's edges can shift together in several views. A pet
        # needs ground contact, so don't let residuals inside furniture start
        # or refresh a track. Keep predicting through brief occlusions.
        measurements = [
            (kind, xz, group)
            for kind, xz, group in fuse(views)
            if kind != "pet"
            or not any(np.all((box[:2] < xz) & (xz < box[2:])) for box in shell.furniture)
        ]

        # Prefer consensus. During occlusion a single silhouette can still
        # constrain lateral motion, but its ground range is much less reliable.
        def cost_for(t: Track, kind: str, xz: np.ndarray, group: list[Blob]) -> float:
            if t.kind != kind:
                return 100.0
            distance = float(np.linalg.norm(t.motion.predict(ms, shell, t.radius) - xz))
            return distance + (0.4 if len(group) == 1 and len(views) > 1 else 0.0)

        matches = {}
        if self.tracks and measurements:
            cost = np.array(
                [
                    [cost_for(t, kind, xz, group) for kind, xz, group in measurements]
                    for t in self.tracks
                ]
            )
            rows, cols = linear_sum_assignment(cost)
            matches = {j: self.tracks[i] for i, j in zip(rows, cols) if cost[i, j] < 0.85}
        for j, (kind, xz, group) in enumerate(measurements):
            t = matches.get(j)
            if len(group) == 1 and len(views) > 1:
                if t is None or not t.confirmed:
                    continue
                prior = t.motion.predict(ms, shell, t.radius)
                ray = group[0].ray[[0, 2]]
                unit = ray / np.linalg.norm(ray)
                xz = xz - unit * np.dot(xz - prior, unit)
            if t is None:
                t = Track(str(uuid4()), kind, Motion(xz, ms), [], xz)
                self.tracks.append(t)
            t.motion.observe(xz, ms, shell, t.radius)
            t.evidence = [b.view.frame.ref for b in group]
            # A small stationary box is ambiguous until it actually moves.
            t.confirmed |= kind == "person" or bool(np.linalg.norm(xz - t.origin) > 0.09)
            if t.confirmed:
                for b in group:
                    x, y, w, h = b.rect
                    cv2.rectangle(b.view.movers, (x - 4, y - 4), (x + w + 4, y + h + 4), 1, -1)
        return [t for t in self.tracks if t.confirmed]
