"""Geometric selection and construction of anonymous model inputs."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from draw.contract import (
    Camera,
    ContextPhoto,
    DrawBundle,
    DrawError,
    SkippedSensor,
    render,
    render_depth,
)
from draw.frames import Frame
from draw.steps import step
from register.mesh import Mesh, checkpoint

STRICT_OVERLAP = 0.05
GAP_MINIMUM = 0.01  # share of all target points

Estimate = Callable[[np.ndarray, Camera], Awaitable[tuple[np.ndarray, float]]]


def surface(camera: Camera, depth: np.ndarray) -> np.ndarray:
    h, w = depth.shape
    y, x = np.nonzero(depth)
    return camera.unproject(
        np.column_stack(((x + 0.5) * camera.width / w, (y + 0.5) * camera.height / h, depth[y, x]))
    )


def project(camera: Camera, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    front = np.flatnonzero((points - camera.c2w[:3, 3]) @ camera.c2w[:3, 2] > 0)
    uvz = camera.project(points[front])
    inside = ((uvz[:, :2] >= 0) & (uvz[:, :2] < camera.size)).all(1)
    return front[inside], uvz[inside]


def scan_depth(target: Camera, scans: list[Frame], size: tuple[int, int] = (160, 90)) -> np.ndarray:
    """Without a mesh, z-buffer the scan's own depth samples onto the target grid."""
    nearest = np.full(size[::-1], np.inf)
    for f in scans:
        checkpoint()
        if f.depth is not None:
            _, uvz = project(target, surface(f.camera, f.depth))
            x, y = (uvz[:, :2] * size / target.size).astype(int).T
            np.minimum.at(nearest, (y, x), uvz[:, 2])
    nearest[np.isinf(nearest)] = 0
    return nearest


def depth_factor(camera: Camera, depth: np.ndarray, mesh: Mesh | None, scans: list[Frame]) -> float:
    # The only allowed comparison with live depth is one global scale per estimated
    # photo. Never infer changes, select photos or adjust individual pixels from it.
    reference = render_depth(mesh, camera) if mesh else None
    if scans and (reference is None or np.count_nonzero(reference) * 10 < depth.size):
        reference = scan_depth(camera, scans, camera.size)
    if reference is None:
        return 1.0
    overlap = (reference > 0) & (depth > 0)
    if np.count_nonzero(overlap) * 10 < depth.size:
        return 1.0
    factor = float(np.median(reference[overlap].astype(np.float64) / depth[overlap]))
    return factor if 1 / 3 <= factor <= 3 else 1.0


def coverage_camera(c: Camera) -> Camera:
    return Camera(160, 90, c.fx / 8, c.fy / 8, c.cx / 8, c.cy / 8, c.c2w)


def visibility(
    frame: Frame,
    c: Camera,
    points: np.ndarray,
    mesh: Mesh | None,
    scans: list[Frame],
) -> np.ndarray:
    seen = np.zeros(len(points), bool)
    camera = coverage_camera(c)
    ids, uvz = project(camera, points)
    if not len(ids):
        return seen
    # Live depth (including phone depth) is never an input to coverage.
    z = render_depth(mesh, camera) if mesh is not None else None
    if z is None and not frame.live:
        z = frame.depth
        if z is not None:
            camera = frame.camera
            # The scan depth covers the full source, including outside this window.
            inside, uvz = project(camera, points[ids])
            ids = ids[inside]
    if z is None and scans:
        z = scan_depth(camera, scans)
    if z is None:
        seen[ids] = True
    else:
        x, y = (uvz[:, :2] * z.shape[::-1] / camera.size).astype(int).T
        visible = z[y, x]
        # One projected sample footprint for depth quantization on sloping faces.
        footprint = uvz[:, 2] * max(
            camera.width / z.shape[1] / camera.fx, camera.height / z.shape[0] / camera.fy
        )
        seen[ids] = (visible > 0) & (uvz[:, 2] <= visible + footprint)
    return seen


@dataclass(eq=False)
class Candidate:
    frame: Frame
    window: Camera
    seen: np.ndarray
    index: int
    evaluated: bool = False

    @property
    def sharp(self) -> float:
        return self.frame.sharp


def windows(frames: list[Frame]) -> list[tuple[Frame, Camera]]:
    views: list[tuple[Frame, Camera]] = []
    for raw in frames:
        checkpoint()
        frame = raw.upright()
        views.extend((frame, c) for c in frame.windows())
    return views


def gap_indices(
    covered: np.ndarray, views: list[np.ndarray], overlap: float = STRICT_OVERLAP
) -> list[int]:
    """Each view must add 1% of all target points. Bound overlap with live coverage only."""
    remaining = ~covered
    minimum = GAP_MINIMUM * covered.size
    allowed = overlap * np.count_nonzero(covered)
    candidates = [i for i, seen in enumerate(views) if np.count_nonzero(seen & covered) <= allowed]
    selected: list[int] = []
    while candidates and remaining.any() and len(selected) < 4:
        best = max(candidates, key=lambda i: np.count_nonzero(views[i] & remaining))
        if np.count_nonzero(views[best] & remaining) < minimum:
            break
        selected.append(best)
        remaining &= ~views[best]
        candidates.remove(best)
    return selected


def choose(
    target: Camera,
    live: list[Frame],
    scans: list[Frame],
    mesh: Mesh | None,
    points: np.ndarray,
    limit: int,
    *,
    strict_scans: bool = False,
) -> tuple[list[Candidate], list[SkippedSensor]]:
    chosen: list[Candidate] = []
    covered = np.zeros(len(points), bool)

    def rank(c: Candidate) -> tuple:
        m = c.frame.camera.c2w
        # Additional baseline and optical-axis separation break otherwise equal views.
        variety = min(
            (
                np.linalg.norm(m[:3, 3] - f.window.c2w[:3, 3])
                + np.linalg.norm(m[:3, 2] - f.window.c2w[:3, 2])
                for f in chosen
            ),
            default=0,
        )
        alignment = m[:3, 2] @ target.c2w[:3, 2]
        return (
            np.count_nonzero(c.seen & ~covered),
            np.count_nonzero(c.seen),
            c.sharp >= 12,
            variety,
            c.sharp,
            alignment,
            c.frame.sensor,
            c.frame.stamp,
            -c.index,  # stable max in original window order
        )

    if limit < 1:
        raise DrawError("over_limit", billed=False)

    def candidates(pool: list[Frame]) -> list[Candidate]:
        result = []
        for i, (frame, window) in enumerate(windows(pool)):
            checkpoint()
            ids, _ = project(coverage_camera(window), points)
            if frame.live or not len(points) or len(ids):
                possible = np.zeros(len(points), bool)
                possible[ids] = True
                result.append(Candidate(frame, window, possible, i))
        return result

    def evaluate(c: Candidate) -> bool:
        if not c.evaluated:
            checkpoint()
            c.seen = visibility(c.frame, c.window, points, mesh, scans)
            c.evaluated = True
        return c.frame.live or not len(points) or bool(c.seen.any())

    def take(group: list[Candidate], n: int) -> None:
        while group and len(chosen) < n:
            checkpoint()
            uncovered = ~covered
            # Until evaluated, seen is the entire frustum. Both leading rank
            # components are upper bounds. Equal bounds still need all tie-breaks.
            bounds = [
                (np.count_nonzero(c.seen & uncovered), np.count_nonzero(c.seen)) for c in group
            ]
            best = None
            score: tuple = ()
            for i in sorted(range(len(group)), key=bounds.__getitem__, reverse=True):
                checkpoint()
                if bounds[i] < score[:2]:
                    break
                c = group[i]
                if evaluate(c) and (value := rank(c)) > score:
                    best, score = c, value
            if best is None:
                break
            group.remove(best)
            chosen.append(best)
            covered[:] |= best.seen

    current = candidates(live)
    if strict_scans and live:
        take(current, min(8, limit))
        if len(chosen) < limit and not covered.all():
            # A frustum bounds the gain, so most scan windows need no render.
            minimum = GAP_MINIMUM * len(points)
            history = [
                c
                for c in candidates(scans)
                if np.count_nonzero(c.seen & ~covered) >= minimum and evaluate(c)
            ]
            indices = gap_indices(covered, [c.seen for c in history])
            chosen = [history[i] for i in indices[: limit - len(chosen)]] + chosen
    else:
        history = candidates(scans)
        quota = (limit + 1) // 2
        # Only surplus live windows need a count. Stop once scans can fill their half.
        if len(current) > quota and limit > quota:
            count = 0
            for c in sorted(history, key=lambda c: np.count_nonzero(c.seen), reverse=True):
                count += evaluate(c)
                if count == limit - quota:
                    break
            quota = limit - count
        take(current, quota)
        take(history, limit)
    used = {c.frame.sensor for c in chosen if c.frame.live}
    return chosen, [SkippedSensor(f.sensor, "over_limit") for f in live if f.sensor not in used]


LiveInputs = dict[int, tuple[np.ndarray, np.ndarray, float]]


async def live_inputs(views: list[tuple[int, Frame, Camera]], estimate: Estimate) -> LiveInputs:
    result = {}
    async with step("live_depth"):
        for i, frame, camera in views:
            rgb, depth = await asyncio.to_thread(frame.rectify, camera)
            scale = 1.0
            if depth is None:
                depth, scale = await estimate(rgb, camera)
            result[i] = rgb, depth, scale
    return result


async def build(
    target: Camera,
    instant: int,
    live: list[Frame],
    scans: list[Frame],
    skipped: list[SkippedSensor],
    mesh: Mesh | None,
    limit: int,
    estimate: Estimate,
    *,
    strict_scans: bool = False,
    early: Awaitable[LiveInputs] | None = None,
    classify: Callable[[set[str]], bool] | None = None,
) -> DrawBundle:
    async with step("choose_photos"):
        guide = await asyncio.to_thread(render, mesh, target) if mesh else None
        if guide:
            # Sample actual guide pixel centres, preserving the exact ray of every Z.
            z = guide.depth[4::8, 4::8]
            y, x = np.nonzero(z)
            if len(x):
                points = target.unproject(np.column_stack((8 * x + 4.5, 8 * y + 4.5, z[y, x])))
            else:
                # A small known surface may fall entirely between grid samples.
                points = surface(target, guide.depth)[::64]
        else:
            points = surface(target, await asyncio.to_thread(scan_depth, target, scans))
        chosen, extra = await asyncio.to_thread(
            choose, target, live, scans, mesh, points, limit, strict_scans=strict_scans
        )
        if not chosen:
            raise DrawError("no_context", billed=False)
        # Check the selected sources before remote depth estimation sees any pixels.
        simulated = classify({c.frame.sensor for c in chosen}) if classify else False
    views = [(c.index, c.frame, c.window) for c in chosen if c.frame.live]
    inputs = await early if early is not None else await live_inputs(views, estimate)
    async with step("scan_photos"):
        photos = []
        for candidate in chosen:
            checkpoint()
            frame, camera = candidate.frame, candidate.window
            source: Literal["live", "scan"] = "live" if frame.live else "scan"
            kind: Literal["sensor", "estimated", "model3d"] = "sensor"
            scale = 1.0
            depth: np.ndarray | None
            if frame.live:
                rgb, depth, scale = inputs[candidate.index]
                if frame.depth is None:
                    factor = await asyncio.to_thread(depth_factor, camera, depth, mesh, scans)
                    depth = depth * factor
                    scale *= factor
                    kind = "estimated"
            else:
                rgb, depth = await asyncio.to_thread(frame.rectify, camera)
            if not frame.live and mesh and (depth is None or not depth.all()):
                model = await asyncio.to_thread(render_depth, mesh, camera, depth)
                if depth is None:
                    depth, kind = model, "model3d"
                else:
                    depth = np.where(depth > 0, depth, model)
            if depth is None:
                raise DrawError("no_guide", billed=False)
            photos.append(
                ContextPhoto(
                    rgb,
                    camera,
                    depth,
                    source,
                    frame.sensor,
                    frame.stamp,
                    frame.stamp - instant,
                    kind,
                    scale,
                )
            )
        return DrawBundle(
            target, photos, instant, skipped + extra, guide, mesh, simulated=simulated
        )
