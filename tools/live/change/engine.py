"""Multi-view space carving. Vote once per sensor per cell, then require persistence."""

from collections.abc import Callable

import cv2
import numpy as np
from scipy import ndimage  # type: ignore[import-untyped]
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from change.floor_pose import POSITION_JITTER
from change.geometry import CORNERS, render
from change.tiles import ChangeSignal, Tile, Tiles
from change.view import View
from movers.track import Track


def support(view: View, xyz: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Intersect calibrated change rays with voxel centres by inverse projection."""
    u, v, d = view.frame.camera.project(xyz)
    h, w = mask.shape
    ok = (u >= 0) & (u < w) & (v >= 0) & (v < h) & (d > 0)
    ok[ok] = mask[v[ok], u[ok]]
    return ok


def appearance(view: View, tile: Tile) -> np.ndarray:
    # Shading changes brightness. Compare to the range of shaded surface colours.
    mask = np.zeros_like(view.changed)
    for color in {p.color for p in tile.parts}:
        rgb = np.array([(color >> i) & 255 for i in (16, 8, 0)])
        mask |= (
            cv2.inRange(
                view.frame.rgb,
                np.maximum(0, 0.5 * rgb - 14).astype(np.uint8),
                np.minimum(255, rgb + 14).astype(np.uint8),
            )
            > 0
        )
    return mask & view.changed & (view.movers == 0)


def relocate(tile: Tile, views: list[View], stable: np.ndarray) -> Tile | None:
    masks = [appearance(v, tile) for v in views]
    votes = np.sum([support(v, stable, m) for v, m in zip(views, masks)], axis=0)
    cloud = stable[votes >= 2]
    if len(cloud) < 12:
        return None
    # Initialise with ray intersections then register the whole compound against
    # silhouettes. Keep the old shape and refine only the two free translations.
    b = tile.bounds
    delta = np.median(cloud, axis=0) - (b[:3] + b[3:]) / 2
    delta[1] = 0

    def score(shift: np.ndarray) -> float:
        moved = tile.translate(shift)
        scores = []
        for view, mask in zip(views, masks):
            camera = view.frame.camera
            ids = np.zeros(mask.shape, np.int32)
            render(list(moved.parts), camera.pose, len(mask), intrinsics=camera.intrinsics, ids=ids)
            shape = (ids > 0) & (view.movers == 0)
            if shape.sum() > 20:
                scores.append(float((shape & mask).sum() / shape.sum()))
        return sorted(scores)[-2] if len(scores) >= 2 else 0.0

    best = 0.0
    for step in (0.16, 0.06, 0.02):
        centre = delta.copy()
        for dx in (-step, 0.0, step):
            for dz in (-step, 0.0, step):
                candidate = centre + np.array([dx, 0, dz])
                fit = score(candidate)
                if fit > best:
                    best, delta = fit, candidate
    return (
        tile.translate(delta) if best > 0.55 and np.linalg.norm(delta) > POSITION_JITTER else None
    )


def fit_added(points: np.ndarray, views: list[View], usable: list[np.ndarray]) -> Tile | None:
    """Fit the silhouette extents. A visual hull alone inflates the box at every refresh."""
    targets = []
    colors = []
    for view, mask in zip(views, usable):
        u, v, _ = view.frame.camera.project(points)
        _, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
        label = np.argmax(np.bincount(labels[v, u]))
        x, y, w, h, _ = stats[label]
        targets.append(np.array([x, y, x + w - 1, y + h - 1]))
        colors.extend(view.frame.rgb[v, u])

    def residual(params: np.ndarray) -> np.ndarray:
        xyz = params[:3] + CORNERS * params[3:]
        errors = []
        for view, target in zip(views, targets):
            camera = view.frame.camera
            fx, fy, cx, cy = camera.intrinsics
            a, b, c = ((xyz - camera.pose[:3]) @ Rotation.from_quat(camera.pose[3:]).as_matrix()).T
            x, y = cx - fx * a / c, cy + fy * b / c
            errors.extend(np.array([x.min(), y.min(), x.max(), y.max()]) - target)
        return np.array(errors)

    lo, hi = points.min(0) - 0.05, points.max(0) + 0.05
    fit = least_squares(residual, np.r_[(lo + hi) / 2, hi - lo], max_nfev=25)
    if not fit.success or np.max(abs(fit.fun)) > 8 or min(fit.x[3:]) < 0.1:
        return None
    color = int(np.percentile(colors, 90, axis=0).round() @ [65536, 256, 1])
    return Tiles.added(fit.x[:3], fit.x[3:], color)


class Engine:
    def __init__(self, tiles: Tiles, notify: Callable[[ChangeSignal], None] | None = None):
        self.tiles = tiles
        self.notify = notify
        x, z, right, back = tiles.shell.bounds
        axes = [np.arange(lo + 0.05, hi, 0.1) for lo, hi in ((x, right), (0, 2.3), (z, back))]
        self.shape = tuple(map(len, axes))
        self.xyz = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
        self.projections: dict[str, tuple[object, np.ndarray, np.ndarray, np.ndarray]] = {}
        self.age = np.zeros(len(self.xyz), np.int64)
        self.last = -1
        self.count = np.zeros(len(self.xyz), np.int32)

    def vote(self, view: View, mask: np.ndarray) -> np.ndarray:
        # Fixed sensors reuse the same ray-to-voxel map across tile versions.
        frame = view.frame
        cache = self.projections.get(frame.sensor)
        key = (frame.camera, mask.shape)
        if not cache or cache[0] != key:
            u, v, d = frame.camera.project(self.xyz)
            h, w = mask.shape
            valid = np.flatnonzero((u >= 0) & (u < w) & (v >= 0) & (v < h) & (d > 0))
            cache = (key, valid, u[valid], v[valid])
            self.projections[frame.sensor] = cache
        _, valid, u, v = cache
        votes = np.zeros(len(self.xyz), bool)
        votes[valid] = mask[v, u]
        return votes

    def step(self, views: list[View], tracks: list[Track], ms: int) -> ChangeSignal | None:
        if ms <= self.last or len({v.frame.sensor for v in views}) < 2:
            return None
        if ms - self.last > 1000:
            self.count.fill(0)
        self.last = ms
        # A foreground track may be occluded or joined to a larger blob in one view.
        # Suppress its projected volume there too.
        for track in tracks:
            x, z = track.motion.predict(ms, self.tiles.shell, track.radius)
            r = 0.36 if track.kind == "person" else 0.43
            corners = np.array(
                [
                    [x + dx, h, z + dz]
                    for dx in (-r, r)
                    for dz in (-r, r)
                    for h in (0, 1.9 if track.kind == "person" else 0.65)
                ]
            )
            for view in views:
                u, v, d = view.frame.camera.project(corners)
                if (d > 0.05).all():
                    cv2.fillConvexPoly(view.movers, cv2.convexHull(np.c_[u, v].astype(np.int32)), 1)
        usable = [v.changed & (v.movers == 0) for v in views]
        votes = np.sum([self.vote(v, mask) for v, mask in zip(views, usable)], axis=0)
        hit = votes >= 2
        self.age[(self.count == 0) & hit] = ms
        self.count[~hit] = 0
        self.count[hit] += 1
        stable = (self.count >= 3) & (ms - self.age >= 450)
        if not stable.any():
            return None
        cloud = self.xyz[stable]
        evidence = [v.frame.ref for v in views]
        index = 1
        signal = None
        for tile in self.tiles.active.values():
            start = index
            index += len(tile.parts)
            if tile.key.startswith("agent:model:") or tile.name in ("floor", "wall", "rug"):
                continue
            b = tile.bounds
            if not np.any(((cloud >= b[:3] - 0.05) & (cloud <= b[3:] + 0.05)).all(1)):
                continue
            missing = 0
            for view, mask in zip(views, usable):
                old = (view.ids >= start) & (view.ids < index)
                if old.sum() > 40 and (mask & old & ~view.nearer).sum() > 0.62 * old.sum():
                    missing += 1
            if missing >= 2:
                moved = relocate(tile, views, cloud)
                signal = ChangeSignal("moved" if moved else "removed", tile, moved, ms, evidence)
                break
        if not signal:
            # For additions require all overlapping views and a contiguous volume.
            labels, n = ndimage.label((stable & (votes == len(views))).reshape(self.shape))
            if not n:
                return None
            group = np.argmax(np.bincount(labels.ravel())[1:]) + 1
            points = self.xyz[labels.ravel() == group]
            if len(points) < 45:
                return None
            added = fit_added(points, views, usable)
            if not added:
                return None
            signal = ChangeSignal("added", None, added, ms, evidence)
        self.tiles.rebuild(signal)
        self.count.fill(0)
        if self.notify:
            self.notify(signal)
        return signal
