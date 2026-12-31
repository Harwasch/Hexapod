"""Handheld scan walk and geometric visibility on the production target grid."""

import json
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from draw.build import GAP_MINIMUM, STRICT_OVERLAP, visibility
from draw.contract import Camera, ContextPhoto, DrawBundle, render
from draw.frames import Frame
from register.mesh import Mesh
from sim.room import Box, look

from .furnish import textured
from .layout import bounds


def route(seed: int, boxes: list[Box], lens: Camera) -> list[Camera]:
    """Walk between spread-out waypoints on the largest connected free floor."""
    rng = np.random.default_rng([seed, 60])
    half = np.array(boxes[0].size)[[0, 2]] / 2
    grid = np.mgrid[-half[0] : half[0] : 0.2, -half[1] : half[1] : 0.2].transpose(1, 2, 0)
    free = (abs(grid) < half - 0.35).all(2)
    # Treat every piece of scan furniture alike. Allow walking on rugs.
    for box in boxes[6:]:
        low, high = bounds([box])
        if high[1] > 0.03:
            free &= ~((grid > low[[0, 2]] - 0.23) & (grid < high[[0, 2]] + 0.23)).all(2)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(free.astype("B"), connectivity=4)
    free = labels == 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
    cells = np.argwhere(free)
    start = tuple(cells[rng.integers(len(cells))])
    path = [start]
    distance = np.full(len(cells), np.inf)
    for _ in range(10):
        distance = np.minimum(distance, np.linalg.norm(cells - start, axis=1))
        goal = tuple(cells[np.argmax(distance)])
        queue = deque([start])
        parent = {start: start}
        while goal not in parent:
            i, j = queue.popleft()
            for cell in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if free[cell] and cell not in parent:
                    parent[cell] = (i, j)
                    queue.append(cell)
        leg = []
        while goal != start:
            leg.append(goal)
            goal = parent[goal]
        path.extend(reversed(leg))
        start = path[-1]

    cameras = []
    yaw = rng.uniform(-np.pi, np.pi)
    height = rng.uniform(1.4, 1.7)
    for index in np.linspace(0, len(path) - 1, 60).round().astype(int):
        pos = grid[path[index]]
        height = float(np.clip(height + rng.normal(0, 0.075), 1.3, 1.8))
        # Pan around while walking, skipping directions straight into a nearby wall.
        while True:
            yaw += rng.uniform(0.45, 0.95)
            aim = pos + 1.25 * np.array([np.cos(yaw), np.sin(yaw)])
            if (abs(aim) < half).all():
                break
        pitch = rng.uniform(-0.58, 0.32)
        pose = look((pos[0], height, pos[1]), (aim[0], height + 1.25 * np.tan(pitch), aim[1]))
        cameras.append(
            Camera.from_pose7(
                pose,
                width=lens.width,
                height=lens.height,
                fx=lens.fx,
                fy=lens.fy,
                cx=lens.cx,
                cy=lens.cy,
            )
        )
    return cameras


def coverage(mesh: Mesh, target: Camera, cameras: dict[str, Camera]) -> dict[str, np.ndarray]:
    z = render(mesh, target).depth[4::8, 4::8]
    y, x = np.nonzero(z)
    points = target.unproject(np.column_stack([8 * x + 4.5, 8 * y + 4.5, z[y, x]]))
    masks = {"valid": z > 0}
    for key, c in cameras.items():
        frame = Frame(key, 0, np.empty((0, 0, 3), "B"), c, moving=not key.startswith("S"))
        seen = np.zeros_like(z, dtype=bool)
        seen[y, x] = visibility(frame, c, points, mesh, [])
        masks[key] = seen
    return masks


def build_walk(root: Path, name: str) -> None:
    folder = root / "cases" / name
    walk = folder / "walk"
    meta = json.loads((folder / "room.json").read_text())
    boxes = [Box(**b) for b in meta["static"]] + [Box(**b) for g in meta["old"] for b in g]
    mesh = textured(meta["seed"], boxes)
    bundle = DrawBundle.load(folder)
    if not bundle.simulated:
        raise ValueError("Only simulated bundles")
    cameras = {p.sensor_id: p.camera for p in bundle.photos}
    n = sum(p.source == "scan" for p in bundle.photos)
    for i, c in enumerate(route(meta["seed"], boxes, bundle.photos[0].camera)):
        key = f"S{n + i}"
        cameras[key] = c
        r = render(mesh, c)
        offset = -120000 + 1000 * i
        photo = ContextPhoto(
            r.rgb, c, r.depth, "scan", key, bundle.instant + offset, offset, "model3d"
        )
        DrawBundle(c, [photo], bundle.instant, simulated=True).save(walk / key)
    np.savez_compressed(
        walk / "visibility.npz", allow_pickle=False, **coverage(mesh, bundle.target, cameras)
    )
    print(name, "walk built", flush=True)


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


def extra(masks: dict[str, np.ndarray], live: list[str], source: str, limit: float) -> list[str]:
    """Greedy marginal gains. The overlap budget always refers to current views."""
    current = np.logical_or.reduce([masks[k] for k in live])
    valid = masks["valid"]
    keys = [k for k in masks if k.startswith(source)]
    indices = gap_indices(current[valid], [masks[k][valid] for k in keys], limit)
    return [keys[i] for i in indices]


def study(root: Path) -> None:
    """Diagnose old silhouettes only after freezing all geometry-only selections."""
    limits = (0.005, 0.01, 0.02, 0.05, 0.10)
    names = [f"{group}-{i}" for group in ("hard", "earlier") for i in range(1, 5)]
    results = {}
    print("layout     unseen%  limit%   recovered%   scans    old pixels per scan (per object)")
    for name in names + ["base-2", "base-4"]:
        folder = root / "cases" / name
        with np.load(folder / "walk/visibility.npz") as data:
            masks = dict(data)
        live = [k for k in masks if k.startswith("L")]
        unseen = masks["valid"] & ~np.logical_or.reduce([masks[k] for k in live])
        choices = {limit: extra(masks, live, "S", limit) for limit in limits}

        meta = json.loads((folder / "room.json").read_text())
        old = [[Box(**b) for b in group] for group in meta["old"]]
        boxes = [Box(**b) for b in meta["static"]] + [b for group in old for b in group]
        mesh = textured(meta["seed"], boxes)
        cameras = {p.sensor_id: p.camera for p in DrawBundle.load(folder).photos}
        pixels = {}
        for k in sorted({k for keys in choices.values() for k in keys}):
            c = cameras[k] if k in cameras else DrawBundle.load(folder / "walk" / k).target
            z = render(mesh, c).depth
            start = len(meta["static"]) * 12
            counts = []
            for group in old:
                end = start + 12 * len(group)
                isolated = Mesh(mesh.triangles[start:end], mesh.uv[start:end], mesh.texture)
                obj = render(isolated, c).depth
                counts.append(int(np.count_nonzero((obj > 0) & (obj <= z))))
                start = end
            pixels[k] = counts

        rows = []
        for limit, keys in choices.items():
            recovered = np.zeros_like(unseen)
            for k in keys:
                recovered |= masks[k] & unseen
            gain = int(recovered.sum())
            n = int(unseen.sum())
            old_pixels = {k: pixels[k] for k in keys}
            print(
                f"{name:<10} {unseen.mean() * 100:6.1f} {limit * 100:7g} {100 * gain / max(n, 1):12.1f} {len(keys):7}    {old_pixels}"
            )
            rows.append({"limit": limit, "unseen": n, "recovered": gain, "old_pixels": old_pixels})
        results[name] = rows
    (root / "study.json").write_text(json.dumps(results, indent=2))


def unseen_grid(masks: dict[str, np.ndarray]) -> list[list[bool]] | None:
    """One comparable region per layout, independent of scans and earlier frames."""
    unseen = masks["valid"].copy()
    for key, seen in masks.items():
        if key.startswith("L"):
            unseen &= ~seen
    return unseen.tolist() if unseen.mean() >= 0.01 else None
