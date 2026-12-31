"""Geometric selection and construction of anonymous model inputs."""

import asyncio
import hashlib
import heapq
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Literal

import cv2
import numpy as np

from draw.contract import (
    Camera,
    ContextPhoto,
    DrawBundle,
    DrawError,
    Render,
    SkippedSensor,
    render,
    render_depth,
)
from draw.frames import Frame, ScanLens
from draw.steps import step
from register.mesh import Mesh, checkpoint

# A person or object can sit in the hidden space just behind a couch back or table.
HIDDEN_DEPTH_M = 2.0
STRICT_OVERLAP = 0.05
GAP_MINIMUM = 0.01  # share of all target points

Estimate = Callable[[np.ndarray, Camera], Awaitable[tuple[np.ndarray, float]]]


def surface(camera: Camera, depth: np.ndarray, lens: ScanLens | None = None) -> np.ndarray:
    h, w = depth.shape
    y, x = np.nonzero(depth)
    if lens and len(x):
        # Native LiDAR samples have not passed through the JPEG rectification.
        uv = np.column_stack(((x + 0.5) / w, (y + 0.5) / h))
        k = np.array([[lens.fx, 0, lens.cx], [0, lens.fy, lens.cy], [0, 0, 1]])
        d = np.array([lens.k1, lens.k2, lens.p1, lens.p2], float)
        rays = cv2.undistortPoints(uv, k, d).reshape(-1, 2)
        local = np.column_stack((rays, np.ones(len(x)))) * depth[y, x, None]
        return local @ camera.c2w[:3, :3].T + camera.c2w[:3, 3]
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
            _, uvz = project(target, surface(f.camera, f.depth, f.scan_lens))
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


def scan_grid(c: Camera) -> Camera:
    """One z-buffer for all windows, close to the 160-wide live coverage grid."""
    scale = min(1.0, 240 / max(c.size))
    w, h = max(1, round(c.width * scale)), max(1, round(c.height * scale))
    x, y = w / c.width, h / c.height
    return Camera(w, h, c.fx * x, c.fy * y, c.cx * x, c.cy * y, c.c2w)


def unobstructed(
    camera: Camera, uvz: np.ndarray, z: np.ndarray, lens: ScanLens | None = None
) -> np.ndarray:
    if lens:
        u, v = (uvz[:, 0] - camera.cx) / camera.fx, (uvz[:, 1] - camera.cy) / camera.fy
        xy = np.column_stack(lens.pixels(u, v))
        inside = ((xy >= 0) & (xy < 1)).all(1)
        x, y = (xy[inside] * z.shape[::-1]).astype(int).T
        visible = np.zeros(len(xy), z.dtype)
        visible[inside] = z[y, x]
    else:
        x, y = (uvz[:, :2] * z.shape[::-1] / camera.size).astype(int).T
        visible = z[y, x]
    # One projected sample footprint for depth quantization on sloping faces.
    footprint = uvz[:, 2] * max(
        camera.width / z.shape[1] / camera.fx, camera.height / z.shape[0] / camera.fy
    )
    return (visible > 0) & (uvz[:, 2] <= visible + footprint)


def scan_projection(
    frame: Frame, points: np.ndarray, mesh: Mesh | None
) -> tuple[np.ndarray, np.ndarray]:
    ids, uvz = project(frame.camera, points)
    z = frame.mesh_depth
    if z is None and mesh is not None and len(ids):
        # Standalone simulations supply raw frames without a scene cache.
        z = render_depth(mesh, scan_grid(frame.camera))
    if z is not None:
        keep = unobstructed(frame.camera, uvz, z)
    elif frame.depth is not None:
        keep = unobstructed(frame.camera, uvz, frame.depth, frame.scan_lens)
    else:
        return ids, uvz
    return ids[keep], uvz[keep]


def visibility(
    frame: Frame,
    c: Camera,
    points: np.ndarray,
    mesh: Mesh | None,
    scans: list[Frame],
    hidden: np.ndarray | None = None,
) -> np.ndarray:
    seen = np.zeros(len(points), bool)
    if not frame.live:
        ids, _ = scan_projection(frame, points, mesh)
        inside, _ = project(c, points[ids])
        seen[ids[inside]] = True
        return seen

    # Live depth (including phone depth) is never an input to coverage.
    camera = coverage_camera(c)
    ids, uvz = project(camera, points)
    if len(ids):
        z = render_depth(mesh, camera) if mesh is not None else None
        if z is None and any(f.depth is not None for f in scans):
            z = scan_depth(camera, scans)
        seen[ids] = True if z is None else unobstructed(camera, uvz, z)
        if hidden is not None and z is not None:
            x, y = uvz[:, :2].astype(int).T
            first = z[y, x]
            hidden[ids] = (first > 0) & (uvz[:, 2] <= first + HIDDEN_DEPTH_M)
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
    protected: np.ndarray,
) -> list[Candidate]:
    if slots <= 0 or not scans or (strict and protected.all()):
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
    allowed = STRICT_OVERLAP * np.count_nonzero(protected)
    counts = np.zeros(len(points), int)
    queue: list[tuple[float, int, int, ScanScore]] = []
    for raw in scans:
        checkpoint()
        frame = raw.upright()
        visible, uvz = scan_projection(frame, points, mesh)
        if not len(visible):
            continue
        # Crops translate the same rays. Project and test occlusion only once.
        crops = frame.windows()
        c = frame.camera
        f = crops[0].fx
        u = (uvz[:, 0] - c.cx) * (f / c.fx)
        v = (uvz[:, 1] - c.cy) * (f / c.fy)
        rays, _ = directions(c, points[visible])
        angle = degrees(rays, target_rays[visible])
        detail = np.minimum(1, (f / uvz[:, 2]) * (distance[visible] / target.fx))
        quality = detail * np.exp(-((angle / 50) ** 2))
        for window in crops:
            checkpoint()
            x, y = u + window.cx, v + window.cy
            inside = (x >= 0) & (x < window.width) & (y >= 0) & (y < window.height)
            ids = visible[inside]
            if not len(ids):
                continue
            overlap = int(np.count_nonzero(covered[ids]))
            if strict:
                blocked = np.count_nonzero(protected[ids])
                if blocked > allowed or len(ids) - blocked < minimum:
                    continue
            seen = np.zeros(len(points), bool)
            seen[ids] = True
            candidate = Candidate(frame, window, seen, len(queue))
            values = quality[inside]
            if frame.sharp < 12:
                values *= 0.5
            score = ScanScore(candidate, ids, values, rays[inside], np.ones(len(ids)))
            # Prefer new coverage on exact ties, then revision and window order.
            queue.append((-float(values.sum()), overlap, candidate.index, score))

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
            if (
                strict
                and np.count_nonzero(~protected[best.ids] & (counts[best.ids] == 0)) < minimum
            ):
                continue
            gain = best.gain(chosen, counts, points)
            heapq.heappush(queue, (-gain, overlap, index, best))
            continue
        if not chosen:
            cutoff = -negative * 0.01
        counts[best.ids] += 1
        chosen.append(best.candidate)
    return chosen[::-1]


@dataclass
class Repeat:
    """Last Auto geometry. Never retain a live frame or a privacy decision here."""

    key: tuple = ()
    guide: Render | None = None
    seen: dict[int, np.ndarray] = field(default_factory=dict)
    history: list[Candidate] = field(default_factory=list)
    photos: dict[tuple, ContextPhoto] = field(default_factory=dict)


def projection(camera: Camera) -> tuple:
    return camera.size, camera.fx, camera.fy, camera.cx, camera.cy, camera.c2w.tobytes()


def choose(
    target: Camera,
    live: list[Frame],
    scans: list[Frame],
    mesh: Mesh | None,
    points: np.ndarray,
    limit: int,
    *,
    strict_scans: bool = False,
    prior: Repeat | None = None,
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
    current = []
    hidden = []
    for i, (frame, window) in enumerate(windows(live)):
        if prior is not None:
            current.append(Candidate(frame, window, prior.seen[i], i))
            continue
        extra = np.zeros_like(covered) if strict_scans and scans else None
        seen = visibility(frame, window, points, mesh, scans, extra)
        current.append(Candidate(frame, window, seen, i))
        if extra is not None:
            hidden.append(extra)

    def take(n: int) -> None:
        while current and len(chosen) < min(8, n):
            checkpoint()
            best = max(current, key=rank)
            current.remove(best)
            chosen.append(best)
            covered[:] |= best.seen

    take(limit if strict_scans else (limit + 1) // 2)
    if prior is not None:
        # All live windows fit. Their union is invariant to the current
        # sharpness and timestamp tie breaks, so the same scans fill the gaps.
        return prior.history + chosen, []
    protected = covered.copy()
    if hidden:
        for candidate in chosen:
            protected |= hidden[candidate.index]
    history = pick_scans(
        target,
        scans,
        mesh,
        points,
        limit - len(chosen),
        covered,
        strict_scans and bool(live),
        protected,
    )
    if not strict_scans:
        take(limit - len(history))
    chosen = history + chosen
    used = {c.frame.sensor for c in chosen if c.frame.live}
    return chosen, [SkippedSensor(f.sensor, "over_limit") for f in live if f.sensor not in used]


LiveInputs = dict[int, tuple[np.ndarray, np.ndarray, float]]


# Mean absolute difference in mean-centred 8-bit grey, as in the browser.
CHANGE_THRESHOLD = 6.0


@dataclass
class Prepared:
    thumb: np.ndarray
    digest: bytes
    rgb: np.ndarray
    depth: np.ndarray
    scale: float
    geometry: tuple | None = None
    factor: float = 1.0


PreparedViews = dict[tuple, Prepared]


def view_key(frame: Frame, camera: Camera) -> tuple:
    return frame.sensor, frame.version, frame.camera.size, camera.fx, camera.cx, camera.cy


def fingerprint(rgb: np.ndarray) -> tuple[np.ndarray, bytes]:
    small = cv2.resize(rgb, (32, 18), interpolation=cv2.INTER_AREA)
    grey = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return grey - grey.mean(), hashlib.sha256(np.ascontiguousarray(rgb)).digest()


async def live_inputs(
    views: list[tuple[int, Frame, Camera]], estimate: Estimate, cache: PreparedViews | None = None
) -> LiveInputs:
    result: LiveInputs = {}
    keep: PreparedViews = {}
    fingerprints: dict[int, tuple[np.ndarray, bytes]] = {}
    missing: dict[int, tuple[np.ndarray, Camera]] = {}
    fixed_misses: dict[int, tuple[tuple, np.ndarray, bytes]] = {}
    async with step("live_depth"):
        for i, frame, camera in views:
            key = view_key(frame, camera)
            fixed = (
                cache is not None
                and not frame.moving
                and frame.version is not None
                and frame.depth is None
            )
            prior = cache.get(key) if fixed and cache is not None else None
            if fixed:
                if id(frame.rgb) not in fingerprints:
                    fingerprints[id(frame.rgb)] = await asyncio.to_thread(fingerprint, frame.rgb)
                thumb, digest = fingerprints[id(frame.rgb)]
                if prior and np.mean(np.abs(thumb - prior.thumb)) < CHANGE_THRESHOLD:
                    # Always send current colour. Even a small change can be a person.
                    # Keep the depth baseline fixed so slow movements accumulate.
                    if prior.digest != digest:
                        prior.rgb, _ = await asyncio.to_thread(frame.rectify, camera)
                        prior.digest = digest
                    keep[key] = prior
                    result[i] = prior.rgb, prior.depth, prior.scale
                    continue
            rgb, depth = await asyncio.to_thread(frame.rectify, camera)
            if depth is not None:
                result[i] = rgb, depth, 1.0
            else:
                missing[i] = rgb, camera
                if fixed:
                    fixed_misses[i] = key, thumb, digest
        if missing:
            # Here, not at the top: reading a scan must not need LiveKit.
            from draw.depth import Metric

            if isinstance(estimate, Metric):
                estimates = await estimate.many(list(missing.values()))
            else:
                estimates = [await estimate(rgb, camera) for rgb, camera in missing.values()]
            for i, (depth, scale) in zip(missing, estimates, strict=True):
                rgb, _ = missing[i]
                result[i] = rgb, depth, scale
                if i in fixed_misses:
                    key, thumb, digest = fixed_misses[i]
                    keep[key] = Prepared(thumb, digest, rgb, depth, scale)
    if cache is not None:
        cache.clear()
        cache.update(keep)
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
    cache: PreparedViews | None = None,
    geometry: tuple | None = None,
    repeat: Repeat | None = None,
    original: Callable[[int], Awaitable[bytes]] | None = None,
    classify: Callable[[set[str]], bool] | None = None,
) -> DrawBundle:
    async with step("choose_photos"):
        prior = None
        key: tuple = ()
        if repeat is not None and strict_scans and geometry is not None:
            live_views = windows(live)
            if len(live_views) <= min(8, limit) and not any(f.moving for f in live):
                key = (
                    geometry,
                    projection(target),
                    limit,
                    tuple((view_key(f, c), projection(c)) for f, c in live_views),
                )
                if repeat.key == key:
                    prior = repeat
        else:
            repeat = None
        guide = (
            prior.guide
            if prior
            else (await asyncio.to_thread(render, mesh, target) if mesh else None)
        )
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
            choose, target, live, scans, mesh, points, limit, strict_scans=strict_scans, prior=prior
        )
        if not chosen:
            raise DrawError("no_context", billed=False)
        # Check the selected sources before remote depth estimation sees any pixels.
        simulated = classify({c.frame.sensor for c in chosen}) if classify else False
    views = [(c.index, c.frame, c.window) for c in chosen if c.frame.live]
    # Fetch each winning original once while live depth is in flight.
    groups: dict[int, list[int]] = {}
    assembled: dict[int, ContextPhoto] = {}
    scan_keys = {}
    for i, candidate in enumerate(chosen):
        if not candidate.frame.live:
            revision = candidate.frame.scan_revision
            if repeat is not None and revision is not None:
                scan_keys[i] = (geometry, revision, projection(candidate.window))
                if saved_photo := repeat.photos.get(scan_keys[i]):
                    assembled[i] = replace(saved_photo, offset_ms=saved_photo.captured_at - instant)
                    continue
            groups.setdefault(id(candidate.frame), []).append(i)

    def scan_photo(frame: Frame, camera: Camera) -> ContextPhoto:
        rgb, depth = frame.rectify(camera)
        kind: Literal["sensor", "model3d"] = "sensor"
        if mesh and (depth is None or not depth.all()):
            model = render_depth(mesh, camera, depth)
            if depth is None:
                depth, kind = model, "model3d"
            else:
                depth = np.where(depth > 0, depth, model)
        if depth is None:
            raise DrawError("no_guide", billed=False)
        return ContextPhoto(
            rgb,
            camera,
            depth,
            "scan",
            frame.sensor,
            frame.stamp,
            frame.stamp - instant,
            kind,
            scan_revision=frame.scan_revision,
        )

    pending = iter(groups.values())

    async def decode() -> None:
        for indices in pending:
            checkpoint()
            frame = chosen[indices[0]].frame
            jpeg = frame.jpeg
            if frame.scan_revision is not None:
                if original is None:
                    raise DrawError("invalid_bundle", billed=False)
                jpeg = await original(frame.scan_revision)
            if jpeg is not None:
                frame = await asyncio.to_thread(frame.decoded, jpeg)
            for i in indices:
                assembled[i] = await asyncio.to_thread(scan_photo, frame, chosen[i].window)
            del frame

    tasks = [asyncio.create_task(decode()) for _ in range(min(3, len(groups)))]
    try:
        inputs = await early if early is not None else await live_inputs(views, estimate, cache)
        async with step("scan_photos"):
            # Fit the live scales while the same three decode workers fill scan holes.
            for i, candidate in enumerate(chosen):
                checkpoint()
                frame, camera = candidate.frame, candidate.window
                if not frame.live:
                    continue
                kind: Literal["sensor", "estimated"] = "sensor"
                rgb, depth, scale = inputs[candidate.index]
                if frame.depth is None:
                    # The scale belongs to both the original estimate and the
                    # exact geometry used for it. A scan revision changes the key.
                    saved = cache.get(view_key(frame, camera)) if cache else None
                    if saved and geometry is not None and saved.geometry == geometry:
                        factor = saved.factor
                    else:
                        factor = await asyncio.to_thread(depth_factor, camera, depth, mesh, scans)
                        if saved:
                            saved.geometry, saved.factor = geometry, factor
                    depth = depth * factor
                    scale *= factor
                    kind = "estimated"
                assembled[i] = ContextPhoto(
                    rgb,
                    camera,
                    depth,
                    "live",
                    frame.sensor,
                    frame.stamp,
                    frame.stamp - instant,
                    kind,
                    scale,
                )
            await asyncio.gather(*tasks)
            photos = [assembled[i] for i in range(len(chosen))]
            if repeat is not None:
                repeat.photos = {k: photos[i] for i, k in scan_keys.items()}
                if key and prior is None:
                    repeat.key, repeat.guide = key, guide
                    repeat.seen = {c.index: c.seen for c in chosen if c.frame.live}
                    repeat.history = [c for c in chosen if not c.frame.live]
            return DrawBundle(
                target, photos, instant, skipped + extra, guide, mesh, simulated=simulated
            )
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
