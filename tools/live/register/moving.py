"""Place one levelled monocular session from already paired RGB and geometry.v1 poses."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations
from typing import Protocol

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from buildup.worker import intrinsics, valid_pose
from register.automatic import View, locate, reference


class PhoneView(Protocol):
    """The metric SIFT landmarks already computed by app.services.relocalize.View."""

    xyz: np.ndarray
    descriptors: np.ndarray


@dataclass
class Keyframe:
    sensor: str
    ms: int
    pose: np.ndarray  # session-from-camera, xyz and xyzw
    rgb: np.ndarray
    k: np.ndarray | None = None  # normalized


@dataclass(frozen=True)
class Transform:
    yaw_deg: float
    translation: np.ndarray
    scale: float

    def apply(self, pose: np.ndarray) -> np.ndarray:
        """Scale only the camera centre, compose orientation around gravity."""
        turn = Rotation.from_euler("y", self.yaw_deg, degrees=True)
        return np.r_[
            self.translation + self.scale * turn.apply(pose[:3]),
            (turn * Rotation.from_quat(pose[3:])).as_quat(),
        ]


@dataclass(frozen=True)
class Result:
    transform: Transform | None
    confidence: float  # geometric support score, not a probability
    reason: str | None
    inliers: int
    frames: int

    @property
    def state(self) -> str:
        return "registered" if self.transform is not None else "not sure"


@dataclass
class Match:
    session: np.ndarray
    place: np.ndarray
    quality: float


def fit(window: list[Match | None]) -> Result:
    """Exhaustive two-keyframe RANSAC over a bounded window; then refit on consensus."""
    good = [m for m in window if m is not None]

    def unsure(reason: str) -> Result:
        return Result(None, 0.0, reason, 0, len(window))

    if len(good) < 3:
        return unsure("Need three localized views")
    src = np.stack([m.session for m in good])
    dst = np.stack([m.place for m in good])
    relative = Rotation.from_quat(dst[:, 3:]) * Rotation.from_quat(src[:, 3:]).inv()
    matrices = relative.as_matrix()
    # Project relative rotations onto SO(2) about +Y. Use the entire orientation,
    # including tilt and roll, to check whether that yaw is a valid explanation.
    sine = matrices[:, 0, 2] - matrices[:, 2, 0]
    cosine = matrices[:, 0, 0] + matrices[:, 2, 2]
    a, b = src[:, :3], dst[:, :3]

    def estimate(idx: np.ndarray) -> tuple[Transform, np.ndarray, np.ndarray] | None:
        yaw = np.arctan2(sine[idx].sum(), cosine[idx].sum())
        turn = Rotation.from_euler("y", yaw)
        x = turn.apply(a[idx] - a[idx].mean(0))
        energy = (x * x).sum()
        if energy < 1e-6:
            return None
        scale = float((x * (b[idx] - b[idx].mean(0))).sum() / energy)
        if not 0.25 <= scale <= 4:
            return None
        offset = b[idx].mean(0) - scale * turn.apply(a[idx].mean(0))
        position = np.linalg.norm(offset + scale * turn.apply(a) - b, axis=1)
        angle = np.degrees((turn.inv() * relative).magnitude())
        return Transform(float(np.degrees(yaw)), offset, scale), position, angle

    best = np.zeros(len(a), dtype=bool)
    loss = np.inf
    for i, j in combinations(range(len(a)), 2):
        if np.linalg.norm(b[i] - b[j]) < 0.4:
            continue  # yaw alone cannot establish metric scale
        trial = estimate(np.array([i, j]))
        if trial is None:
            continue
        _, metres, degrees = trial
        error = np.maximum(metres / 0.06, degrees / 2)
        mask = error <= 1
        cost = np.minimum(error, 1).sum()
        if mask.sum() > best.sum() or (mask.sum() == best.sum() and cost < loss):
            best, loss = mask, cost

    if best.sum() < 3 or best.sum() < 0.6 * len(window):
        return unsure("Insufficient motion or inconsistent views")
    solution = estimate(best)
    if solution is None:
        return unsure("Unstable scale")
    transform, metres, degrees = solution
    keep = (metres <= 0.06) & (degrees <= 2)
    count = int(keep.sum())
    if count < 3 or count < 0.6 * len(window) or not np.array_equal(best, keep):
        return unsure("Inconsistent views")
    # A consensus about the past cannot certify today's newest sensor pose.
    # A later agreeing observation can restore the fit without losing the window.
    if window[-1] is None or not keep[-1]:
        return unsure("Recent views disagree")
    points = b[keep]
    spread = np.linalg.norm(points[:, None] - points, axis=2).max()
    if spread < 0.4:
        return unsure("Move farther to estimate scale")
    quality = np.mean([m.quality for m, ok in zip(good, keep, strict=True) if ok])
    support = (count / len(window)) * min(1, spread) * min(1, count / 5)
    residual = np.hypot(metres[keep] / 0.06, degrees[keep] / 2).mean()
    return Result(transform, float(quality * support / (1 + residual)), None, count, len(window))


class Session:
    """One instance per sensor tracking origin. Only the last 12 localizations are retained."""

    def __init__(self, place: Iterable[Frame | PhoneView]):
        self.views = []
        for view in place:
            if isinstance(view, Frame):
                ref = reference(view, fixed=False)
                if ref is not None:
                    self.views.append(ref)
            elif len(view.xyz) >= 16:
                self.views.append(View(view.xyz, view.descriptors))
        self.matches: deque[Match | None] = deque(maxlen=12)
        self.sensor: str | None = None
        self.stamp = -1

    def update(self, keyframes: Iterable[Keyframe | Frame]) -> Result:
        """Consume new paired keyframes in sensor clock order, ignoring replays."""
        for frame in keyframes:
            if self.sensor is not None and self.sensor != frame.sensor:
                raise ValueError("A session belongs to one sensor")
            if frame.ms <= self.stamp:
                continue
            self.sensor = frame.sensor
            self.stamp = frame.ms
            pose = np.asarray(frame.pose, dtype=float)
            match = None
            if valid_pose(pose):
                k = intrinsics({"k": frame.k}) if frame.k is not None else None
                result = locate(self.views, frame.rgb, reported=k)
                if result["registration"] == "registered":
                    match = Match(pose.copy(), np.array(result["pose"]), result["quality"])
            self.matches.append(match)
        return fit(list(self.matches))
