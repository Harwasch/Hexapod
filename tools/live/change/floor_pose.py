"""Fit a rigid compound to one camera's clear before/after silhouettes."""

from dataclasses import dataclass
from math import atan2, cos, pi, sin

import cv2
import numpy as np
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from change.geometry import CORNERS, Box
from movers.single import Mount

# A hypothesis must explain both the old vacancy and the new occupancy.
MIN_FIT = 0.82
MIN_MARGIN = 0.04
POSITION_JITTER = 0.035
TURN_JITTER = 0.10


def wrap(a: float) -> float:
    return (a + pi) % (2 * pi) - pi


def yaw(pose: list[float]) -> float:
    return 2 * atan2(pose[4], pose[6])


def transform(points: np.ndarray, pose: list[float]) -> np.ndarray:
    return Rotation.from_quat(pose[3:]).apply(points) + pose[:3]


def local_parts(obj: dict) -> np.ndarray:
    box = obj["box"]
    corners = np.vstack([transform(CORNERS * p["size"], p["pose"]) for p in obj["parts"]])
    if obj.get("offset"):
        corners = transform(corners, obj["offset"])
    return Rotation.from_quat(box["rotation"]).inv().apply(corners - box["center"])


def supported(floors: list[Box], x: float, bottom: float, z: float) -> bool:
    for floor in floors:
        if floor.name != "floor":
            continue
        a, b, c = floor.center
        w, h, d = floor.size
        u, v = x - a, z - c
        co, si = cos(floor.yaw), sin(floor.yaw)
        if (
            abs(bottom - b - h / 2) <= 0.05
            and abs(co * u - si * v) <= w / 2
            and abs(si * u + co * v) <= d / 2
        ):
            return True
    return False


@dataclass
class Fit:
    pose: list[float]
    score: float


class Projection:
    def __init__(self, mount: Mount, shape: tuple[int, ...], obj: dict):
        self.mount = mount
        self.h, self.w = shape[:2]
        self.fx, self.fy, self.cx, self.cy = np.array(mount.camera.intrinsics) * [
            self.w,
            self.h,
            self.w,
            self.h,
        ]
        self.eye = np.array(mount.camera.pose[:3])
        self.camera = Rotation.from_quat(mount.camera.pose[3:]).as_matrix()
        self.parts = local_parts(obj)
        self.y = obj["box"]["center"][1]

    def pixels(self, p: np.ndarray) -> np.ndarray:
        x, z, a = p
        c, s = cos(a), sin(a)
        world = self.parts @ [[c, 0, -s], [0, 1, 0], [s, 0, c]] + [x, self.y, z]
        u, v, w = ((world - self.eye) @ self.camera).T
        d = np.maximum(-w, 0.01)
        r = (u * u + v * v) / (d * d)
        k, l = self.mount.radial
        scale = (1 + r * (k + l * r)) / d
        return np.array([self.cx + self.fx * u * scale, self.cy - self.fy * v * scale]).T

    def mask(self, p: np.ndarray) -> np.ndarray:
        mask = np.zeros((self.h, self.w), np.uint8)
        xy = self.pixels(p)
        if (xy.min(0) < 1).any() or (xy.max(0) > [self.w - 2, self.h - 2]).any():
            return mask
        for poly in np.rint(xy).astype(np.int32).reshape(-1, 8, 2):
            cv2.fillConvexPoly(mask, cv2.convexHull(poly), 1)
        return mask

    def match(self, target: np.ndarray) -> Fit | None:
        left, top, width, height = cv2.boundingRect(target)
        ray = self.mount.ray((left + width / 2) / self.w, (top + height / 2) / self.h)
        if abs(ray[1]) < 0.01 or (self.y - self.eye[1]) / ray[1] <= 0:
            return None
        x, _, z = self.eye + ray * ((self.y - self.eye[1]) / ray[1])
        edges = np.array([left, top, left + width - 1, top + height - 1])
        area = cv2.countNonZero(target)

        def residual(p: np.ndarray) -> np.ndarray:
            xy = self.pixels(p)
            return np.concatenate((xy.min(0), xy.max(0))) - edges

        def score(p: np.ndarray) -> float:
            mask = self.mask(p)
            overlap = cv2.countNonZero(cv2.bitwise_and(target, mask))
            return overlap / (area + cv2.countNonZero(mask) - overlap)

        # Seed all four quadrants. A nearly equal distant optimum is ambiguity,
        # even if a box fit happens to suggest one particular front.
        candidates = []
        for a in np.arange(-pi, pi, pi / 6):
            start = np.array([x, z, a])
            fit = least_squares(
                residual, start, max_nfev=10, bounds=(start - [2, 2, 0.4], start + [2, 2, 0.4])
            )
            p = fit.x
            best = score(p)
            for step in (0.04, 0.02, 0.01, 0.005):
                for axis in np.diag([step, step, step * 2]):
                    for q in (p + axis, p - axis):
                        quality = score(q)
                        if quality > best:
                            p, best = q, quality
            candidates.append((best, p))
        best, p = max(candidates, key=lambda item: item[0])
        if best < MIN_FIT or any(
            best - v < MIN_MARGIN and abs(wrap(q[2] - p[2])) > 0.4 for v, q in candidates
        ):
            return None
        # A few noisy outer pixels can pull the initial bounding-box fit in
        # depth. Refine the winning silhouette jointly in both horizontal axes.
        for step in (0.02, 0.01, 0.005):
            for _ in range(3):
                previous = best
                for dx in (-step, 0, step):
                    for dz in (-step, 0, step):
                        if not (dx or dz):
                            continue
                        q = p + [dx, dz, 0]
                        quality = score(q)
                        if quality > best:
                            best, p = quality, q
                if best == previous:
                    break
        a = wrap(float(p[2]))
        return Fit([float(p[0]), self.y, float(p[1]), 0, sin(a / 2), 0, cos(a / 2)], best)


def monochrome(image: np.ndarray) -> bool:
    return bool(np.ptp(image[::8, ::8], axis=2).mean() < 3)


def infrared(before: np.ndarray, after: np.ndarray, old: np.ndarray) -> np.ndarray | None:
    """Use opposite luma changes at source and destination when colour is absent."""

    def smooth(image: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
        return cv2.GaussianBlur(gray.astype(np.float32), (9, 9), 1.8)

    first, last = smooth(before), smooth(after)
    gain = np.median(last[::6, ::6] / np.maximum(first[::6, ::6], 1))
    if not 0.65 < gain < 1.5:
        return None
    diff = last - first * gain
    noise = np.median(np.abs(diff[::6, ::6]))
    threshold = max(5.0, 4 * noise)
    core = cv2.erode(old, np.ones((5, 5), np.uint8))
    changes = diff[(core > 0) & (np.abs(diff) > threshold)]
    if len(changes) < 0.1 * old.sum():
        return None
    direction = np.sign(changes).mean()
    if abs(direction) < 0.7:
        return None
    diff *= np.sign(direction)
    # Retain overlapping support for rotations. Remove pieces not connected to
    # a substantial gain, including remnants of the original silhouette.
    target = (((old > 0) & (diff < threshold)) | (diff < -threshold)).astype(np.uint8)
    target = cv2.morphologyEx(target, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    target = cv2.morphologyEx(target, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(target)
    added = np.bincount(labels[(target > 0) & (old == 0)], minlength=len(stats))
    keep = (added > max(0.03 * old.sum(), 0.12 * added.max())) & (stats[:, 4] < old.sum() * 6)
    keep &= stats[:, 4] >= 0.1 * target.sum()
    filtered = keep[labels].astype(np.uint8)
    return filtered if exchanged(old, filtered, old, target) else None


def silhouette(before: np.ndarray, after: np.ndarray, old: np.ndarray) -> np.ndarray | None:
    """Learn colours only from this camera's occupied pixels. Reject poor baselines."""
    if cv2.countNonZero(old) < 100:
        return None
    was_gray, is_gray = monochrome(before), monochrome(after)
    if was_gray or is_gray:
        if was_gray and is_gray:
            return infrared(before, after, old)
        return None
    inner = cv2.erode(old, np.ones((3, 3), np.uint8))

    def chromaticity(image: np.ndarray) -> np.ndarray:
        scale = 192 / np.maximum(48, image.max(2, keepdims=True).astype(np.float32))
        return (image * scale).astype(np.uint8)

    # Robust global exposure and white-balance gain from this view. Exclude
    # deep shadows and saturation, where the channel ratio is unstable.
    left, right = before[::8, ::8], after[::8, ::8]
    valid = ((left > 24) & (left < 240) & (right > 24) & (right < 240)).all(axis=2)
    if valid.sum() >= 100:
        gains = np.median(left[valid] / right[valid], axis=0)
        if gains.min() < 0.5 or gains.max() > 2:
            return None
        levels = np.clip(np.arange(256)[:, None] * gains, 0, 255)
        after = cv2.LUT(after, np.rint(levels).astype(np.uint8).reshape(256, 1, 3))
    before = chromaticity(before)
    samples = before[inner > 0]
    if len(samples) < 100:
        return None
    # Normalized colours cover newly exposed faces in different lighting.
    colors, counts = np.unique(samples // 16, axis=0, return_counts=True)
    current = chromaticity(after)

    def segment(image: np.ndarray) -> np.ndarray:
        mask = np.zeros_like(old)
        for index in counts.argsort()[::-1][:12]:
            if counts[index] < 0.025 * len(samples):
                break
            center = colors[index].astype(float) * 16 + 8
            mask |= cv2.inRange(image, center - 26, center + 26)
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) // 255

    prior = segment(before)
    ring = cv2.dilate(old, np.ones((9, 9), np.uint8)) - old
    if prior[old > 0].mean() < 0.85 or prior[ring > 0].mean() > 0.25:
        return None
    mask = segment(current)
    # Select the components gaining occupancy, including overlapping turns.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    added = np.bincount(labels[(mask > 0) & (prior == 0)], minlength=len(stats))
    keep = (added > 0.03 * old.sum()) & (stats[:, 4] < old.sum() * 6)
    if not keep.any():
        if mask[old > 0].mean() > 0.95:
            return old
        return None
    target = keep[labels].astype(np.uint8)
    return target if exchanged(old, target, prior, mask) else None


def exchanged(old: np.ndarray, target: np.ndarray, prior: np.ndarray, current: np.ndarray) -> bool:
    # Opposite one-pixel camera shifts can change both sides of an edge.
    # Require new area outside BOTH the projection and the observed source,
    # plus real vacancy inside the previously occupied projection.
    kernel = np.ones((5, 5), np.uint8)
    arrival = target > cv2.dilate(old | prior, kernel)
    # Check the whole current view. Dropping an unchanged component when
    # selecting candidates must not create a synthetic vacancy there.
    vacancy = (old & prior) > cv2.dilate(current, kernel)
    return bool(min(arrival.sum(), vacancy.sum()) >= 0.03 * old.sum())


def solve(
    obj: dict,
    pose: list[float],
    mount: Mount,
    floors: list[Box],
    before: np.ndarray,
    after: np.ndarray,
) -> Fit | None:
    bottom = pose[1] - obj["box"]["size"][1] / 2
    if not supported(floors, pose[0], bottom, pose[2]) or before.shape != after.shape:
        return None
    view = Projection(mount, before.shape, obj)
    old = view.mask(np.array([pose[0], pose[2], yaw(pose)]))
    target = silhouette(before, after, old)
    if target is None:
        return None
    if target is old:
        return Fit(pose, 1)
    fit = view.match(target)
    if fit and monochrome(after) and fit.score < 0.9:
        return None
    if fit is None or not supported(floors, fit.pose[0], bottom, fit.pose[2]):
        return None
    if (
        np.linalg.norm(np.subtract(fit.pose[:3], pose[:3])) <= POSITION_JITTER
        and abs(wrap(yaw(fit.pose) - yaw(pose))) <= TURN_JITTER
    ):
        return Fit(pose, fit.score)
    return fit
