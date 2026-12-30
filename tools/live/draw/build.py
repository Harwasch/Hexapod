"""Geometric selection and construction of anonymous model inputs."""

import asyncio
import heapq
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
    z = None if frame.live else frame.mesh_depth
    if z is None and mesh is not None:
        z = render_depth(mesh, camera)
    elif not frame.live:
        if z is None:
            z = frame.depth
        if z is not None:
            camera = frame.camera
            # The scan depth covers the full source, including outside this window.
            inside, uvz = project(camera, points[ids])
            ids = ids[inside]
    if z is None and scans and frame.live:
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


RETURNS = np.array([1, 0.5, 0.25, 0.08, 0.03, 0.01])


def directions(camera: Camera, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ray = camera.c2w[:3, 3] - points
    distance = np.linalg.norm(ray, axis=1)
    return ray / np.maximum(distance[:, None], np.finfo(float).tiny), distance


def degrees(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", a, b), -1, 1)))


@dataclass
class ScanScore:
    candidate: Candidate
    ids: np.ndarray
    quality: np.ndarray
    rays: np.ndarray
    novelty: np.ndarray
    updated: int = 0

    def gain(self, chosen: list[Candidate], counts: np.ndarray, points: np.ndarray) -> float:
        for prior in chosen[self.updated :]:
            checkpoint()
            overlap = prior.seen[self.ids]
            if overlap.any():
                rays, _ = directions(prior.window, points[self.ids[overlap]])
                separation = degrees(self.rays[overlap], rays)
                self.novelty[overlap] = np.minimum(self.novelty[overlap], separation / 10)
        self.updated = len(chosen)
        weight = RETURNS[np.minimum(counts[self.ids], len(RETURNS) - 1)]
        return float(np.sum(self.quality * weight * self.novelty))


def pick_scans(
    target: Camera,
    scans: list[Frame],
    mesh: Mesh | None,
    points: np.ndarray,
    slots: int,
    covered: np.ndarray,
    strict: bool,
) -> list[Candidate]:
    if slots <= 0 or not scans or (strict and covered.all()):
        return []
    if not len(points):
        # No surface to score. Keep one centred view per source, as before.
        fallback: list[Candidate] = []
        for raw in scans:
            checkpoint()
            frame = raw.upright()
            fallback.append(Candidate(frame, frame.windows(single=True)[0], covered, len(fallback)))
        return sorted(fallback, key=lambda c: c.sharp, reverse=True)[:slots][::-1]

    target_rays, distance = directions(target, points)
    minimum = GAP_MINIMUM * len(points)
    allowed = STRICT_OVERLAP * np.count_nonzero(covered)
    counts = np.zeros(len(points), int)
    queue: list[tuple[float, int, int, ScanScore]] = []
    for raw in scans:
        checkpoint()
        frame = raw.upright()
        for window in frame.windows():
            checkpoint()
            seen = visibility(frame, window, points, mesh, scans)
            if not seen.any() or (strict and np.count_nonzero(seen & covered) > allowed):
                continue
            ids = np.flatnonzero(seen)
            if strict and np.count_nonzero(~covered[ids]) < minimum:
                continue
            rays, _ = directions(window, points[ids])
            angle = degrees(rays, target_rays[ids])
            z = (points[ids] - window.c2w[:3, 3]) @ window.c2w[:3, 2]
            detail = np.minimum(1, (window.fx / z) * (distance[ids] / target.fx))
            quality = detail * np.exp(-((angle / 50) ** 2))
            if frame.sharp < 12:
                quality *= 0.5
            candidate = Candidate(frame, window, seen, len(queue))
            score = ScanScore(candidate, ids, quality, rays, np.ones(len(ids)))
            # Prefer new coverage on exact ties, then revision and window order.
            queue.append(
                (-float(quality.sum()), int(np.count_nonzero(covered[ids])), candidate.index, score)
            )

    # Every gain can only decrease. Re-score the largest upper bound until
    # the winner is current. Sums share the same denominator (all target points).
    heapq.heapify(queue)
    chosen: list[Candidate] = []
    cutoff = 0.0
    while queue and len(chosen) < slots:
        checkpoint()
        negative, overlap, index, best = heapq.heappop(queue)
        if -negative < cutoff or negative >= 0:
            break
        if best.updated < len(chosen):
            if strict and np.count_nonzero(~covered[best.ids] & (counts[best.ids] == 0)) < minimum:
                continue
            gain = best.gain(chosen, counts, points)
            heapq.heappush(queue, (-gain, overlap, index, best))
            continue
        if not chosen:
            cutoff = -negative * 0.01
        counts[best.ids] += 1
        chosen.append(best.candidate)
    return chosen[::-1]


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

    if strict_scans:
        limit = min(16, limit)
    current = [
        Candidate(frame, window, visibility(frame, window, points, mesh, scans), i)
        for i, (frame, window) in enumerate(windows(live))
    ]

    def take(n: int) -> None:
        while current and len(chosen) < min(8, n):
            checkpoint()
            best = max(current, key=rank)
            current.remove(best)
            chosen.append(best)
            covered[:] |= best.seen

    take(limit if strict_scans else (limit + 1) // 2)
    history = pick_scans(
        target, scans, mesh, points, limit - len(chosen), covered, strict_scans and bool(live)
    )
    if not strict_scans:
        take(limit - len(history))
    chosen = history + chosen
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
    original: Callable[[int], Awaitable[bytes]] | None = None,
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
        # Group crops for decoding only. Restore the greedy order for the adapter.
        groups: dict[int, list[int]] = {}
        for i, candidate in enumerate(chosen):
            groups.setdefault(id(candidate.frame), []).append(i)
        crops = {}
        for indices in groups.values():
            checkpoint()
            frame = chosen[indices[0]].frame
            if frame.live:
                continue
            jpeg = frame.jpeg
            if frame.scan_revision is not None:
                if original is None:
                    raise DrawError("invalid_bundle", billed=False)
                jpeg = await original(frame.scan_revision)
            if jpeg is not None:
                frame = await asyncio.to_thread(frame.decoded, jpeg)
            for i in indices:
                crops[i] = await asyncio.to_thread(frame.rectify, chosen[i].window)
            del frame
        photos = []
        for i, candidate in enumerate(chosen):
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
                rgb, depth = crops.pop(i)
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
