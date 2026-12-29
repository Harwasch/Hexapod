"""Geometric selection and construction of anonymous model inputs."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from draw.contract import Camera, ContextPhoto, DrawBundle, DrawError, SkippedSensor, render
from draw.frames import Frame, sharpness
from register.mesh import Mesh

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


def scan_depth(target: Camera, scans: list[Frame]) -> np.ndarray:
    """Without a mesh, z-buffer the scan's own depth samples onto the target grid."""
    nearest = np.full((90, 160), np.inf)
    for f in scans:
        if f.depth is not None:
            _, uvz = project(target, surface(f.camera, f.depth))
            x, y = (uvz[:, :2] * [160, 90] / target.size).astype(int).T
            np.minimum.at(nearest, (y, x), uvz[:, 2])
    nearest[np.isinf(nearest)] = 0
    return nearest


def visibility(
    frame: Frame, points: np.ndarray, mesh: Mesh | None, scans: list[Frame] | None = None
) -> np.ndarray:
    seen = np.zeros(len(points), bool)
    camera = frame.pinhole((160, 90))
    ids, uvz = project(camera, points)
    if not len(ids):
        return seen
    # Live depth (including phone depth) is never an input to coverage.
    z = render(mesh, camera).depth if mesh is not None else None
    if z is None and frame.version is None:
        z = frame.depth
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


@dataclass
class Candidate:
    frame: Frame
    seen: np.ndarray
    sharp: float


def choose(
    target: Camera,
    live: list[Frame],
    scans: list[Frame],
    mesh: Mesh | None,
    points: np.ndarray,
    limit: int,
) -> tuple[list[Frame], list[SkippedSensor]]:
    chosen: list[Frame] = []
    covered = np.zeros(len(points), bool)

    def rank(c: Candidate) -> tuple:
        m = c.frame.camera.c2w
        # Additional baseline and optical-axis separation break otherwise equal views.
        variety = min(
            (
                np.linalg.norm(m[:3, 3] - f.camera.c2w[:3, 3])
                + np.linalg.norm(m[:3, 2] - f.camera.c2w[:3, 2])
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
        )

    if limit < 1:
        raise DrawError("over_limit", billed=False)
    quota = max((limit + 1) // 2, limit - len(scans))
    skipped: list[SkippedSensor] = []
    for pool, n in ((live, quota), (scans, limit)):
        candidates = [
            Candidate(f, visibility(f, points, mesh, scans), sharpness(f.rgb)) for f in pool
        ]
        while candidates and len(chosen) < n:
            best = candidates.pop(max(range(len(candidates)), key=lambda i: rank(candidates[i])))
            chosen.append(best.frame)
            covered |= best.seen
        if pool is live:
            skipped.extend(SkippedSensor(c.frame.sensor, "over_limit") for c in candidates)
    return chosen, skipped


async def build(
    target: Camera,
    instant: int,
    live: list[Frame],
    scans: list[Frame],
    skipped: list[SkippedSensor],
    mesh: Mesh | None,
    limit: int,
    estimate: Estimate,
) -> DrawBundle:
    if not live and not scans:
        raise DrawError("no_context", billed=False)
    guide = await asyncio.to_thread(render, mesh, target) if mesh else None
    if guide:
        # Sample actual guide pixel centres, preserving the exact ray of every Z.
        z = guide.depth[4::8, 4::8]
        y, x = np.nonzero(z)
        points = target.unproject(np.column_stack((8 * x + 4.5, 8 * y + 4.5, z[y, x])))
    else:
        points = surface(target, await asyncio.to_thread(scan_depth, target, scans))
    chosen, extra = await asyncio.to_thread(choose, target, live, scans, mesh, points, limit)
    photos = []
    for frame in chosen:
        camera = frame.pinhole()
        rgb, depth = await asyncio.to_thread(frame.rectify, camera)
        source: Literal["live", "scan"] = "live" if frame.version is not None else "scan"
        kind: Literal["sensor", "estimated", "model3d"] = "sensor"
        scale = 1.0
        if source == "live" and depth is None:
            depth, scale = await estimate(rgb, camera)
            kind = "estimated"
        elif source == "scan" and mesh and (depth is None or not depth.all()):
            model = (await asyncio.to_thread(render, mesh, camera)).depth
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
    return DrawBundle(target, photos, instant, skipped + extra, guide, mesh)
