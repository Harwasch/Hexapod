"""Estimate absent previews from journal snapshots. No device send log is available."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from functools import cache
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]
from scipy.spatial.distance import cdist  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from bench import scan
from bench.agreement import project


def cut(mesh: scan.Geometry) -> Iterator[scan.Geometry]:
    """MeshSchedule.prepare and RoomPreview.copy, including first-use indexing."""
    v, f = mesh
    for start in range(0, len(f), 300):
        group = f[start : start + 300]
        ids, first, inverse = np.unique(group.ravel(), return_index=True, return_inverse=True)
        order = first.argsort()
        yield v[ids[order]], order.argsort()[inverse].reshape(-1, 3).astype("u2")


def bounds(v: np.ndarray) -> np.ndarray:
    return np.r_[v.min(0), v.max(0)]


def match(
    root: Path, snapshot: Path, sensor: str | None
) -> tuple[list[scan.Change], np.ndarray, np.ndarray]:
    """Constrain reconstruction to the selected scan's surviving batch heads.

    Wire serials don't occur in the journal. Assign a distinct (anchor, face
    offset) to each head, minimizing scene box errors and time separation.
    Replay that slot's journal history through the chosen revision. This models
    immediate delivery, not admissions, encoding, coalescing or packet loss.
    """
    data = json.loads(snapshot.read_text())
    start = datetime.fromisoformat(
        json.loads((root / "manifest.json").read_text())["startedAt"]
    ).timestamp()
    visit = min(
        (s for s in data["scans"] if sensor is None or s["sensorId"] == sensor),
        key=lambda s: abs(datetime.fromisoformat(s["startedAt"]).timestamp() - start),
    )
    pose = np.asarray(visit["pose"])
    rot = Rotation.from_quat(pose[3:]).as_matrix()
    heads = [
        e
        for e in data["elements"]
        if e["id"].startswith(f"mesh:{visit['sensorId']}:") and e["class"] == "chunk"
    ]
    if not heads:
        raise ValueError("no mesh heads for scan")
    boxes = np.array([e["bounds"] for e in heads])
    times = np.maximum(0, np.array([e["deviceMs"] for e in heads]) / 1000 - start)
    slots: dict[tuple[str, int], list[tuple[float, scan.Geometry, np.ndarray]]] = {}
    for t, key, mesh, _ in scan.anchors(root):
        if mesh is None:
            continue
        for i, part in enumerate(cut(mesh)):
            box = bounds((part[0] @ rot.T + pose[:3]).astype("f"))
            slots.setdefault((key, i), []).append((t, part, box))
    if len(heads) > len(slots):
        raise ValueError("more heads than journal slots")
    cost = np.empty((len(heads), len(slots)))
    best = np.empty_like(cost, dtype=int)
    for i, history in enumerate(slots.values()):
        # Compare rms coordinate discrepancy in metres. One second of
        # timing ambiguity (journal cadence) costs half an occupancy cell.
        errors = cdist(boxes, [b for _, _, b in history], "sqeuclidean") / 6
        errors += ((times[:, None] - [t for t, _, _ in history]) * 0.025) ** 2
        best[:, i] = errors.argmin(axis=1)
        cost[:, i] = errors.min(axis=1)
    events = []
    residual = []
    histories = list(slots.values())
    for row, col in zip(*linear_sum_assignment(cost), strict=True):
        stop = best[row, col]
        history = histories[col]
        residual.append(np.sqrt(np.mean((boxes[row] - history[stop][2]) ** 2)))
        for i, (t, part, _) in enumerate(history[: stop + 1]):
            if i < stop and t >= times[row]:
                continue
            v, f = part
            events.append(
                (float(times[row]) if i == stop else t, str(col), part, 22 + v.nbytes + f.nbytes)
            )
    return sorted(events, key=lambda e: e[0]), pose, np.array(residual)


@cache
def weights(n: int) -> np.ndarray:
    # occupancy.ts samples a triangular lattice inset 2% toward the centre.
    return (
        np.array([(i, j, n - i - j) for i in range(n + 1) for j in range(n - i + 1)]) * (0.98 / n)
        + 0.02 / 3
    )


class Occupancy:
    """Port of occupancy.ts add/remove and covers, in place coordinates."""

    def __init__(self, boxes: np.ndarray):
        self.origin = np.floor(boxes[:, :3].min(0) / 0.05).astype(int) - 4
        shape = np.floor(boxes[:, 3:].max(0) / 0.05).astype(int) - self.origin + 5
        if np.prod(shape.astype(float)) > 128_000_000:
            raise ValueError("scene too large for benchmark occupancy")
        self.grid = np.zeros(tuple(shape), np.int32)

    def indices(self, p: np.ndarray) -> np.ndarray:
        return np.ravel_multi_index(
            np.moveaxis(np.floor(p / 0.05).astype(int) - self.origin, -1, 0), self.grid.shape
        )

    def keys(self, tri: np.ndarray) -> np.ndarray:
        longest = np.linalg.norm(tri - np.roll(tri, 1, axis=1), axis=2).max(axis=1)
        splits = np.clip(np.ceil(2 * longest / 0.05).astype(int), 1, 24)
        return np.unique(
            np.concatenate(
                [self.indices(weights(n) @ tri[splits == n]).ravel() for n in np.unique(splits)]
            )
        )

    def covers(self, tri: np.ndarray) -> np.ndarray:
        middle = tri.mean(axis=1)
        normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        normal *= 0.025 / np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-20)
        probes = np.concatenate([middle[:, None], tri * 0.7 + middle[:, None] * 0.3], axis=1)
        rays = probes[:, :, None] + normal[:, None, None] * np.arange(-4, 5)[:, None]
        return self.grid.ravel()[self.indices(rays)].any(axis=2).all(axis=1)


def leftovers(
    events: list[scan.Change], pose: np.ndarray, log: list[scan.Frame]
) -> Iterator[scan.Change]:
    """mesh.ts retire, finishDraws and look. Local trims send zero bytes."""
    rot = Rotation.from_quat(pose[3:]).as_matrix()

    def scene(v):
        return (v @ rot.T + pose[:3]).astype("f").astype(float)

    boxes = np.array([bounds(scene(mesh[0])) for _, _, mesh, _ in events if mesh is not None])
    filled = Occupancy(boxes)
    live: dict[str, tuple[scan.Geometry, np.ndarray, np.ndarray]] = {}
    remains: dict[str, tuple[scan.Geometry, np.ndarray]] = {}

    def trim(t, keys, gone):
        if not keys:
            return
        parts = [remains[k][0] for k in keys]
        triangles = np.concatenate([v[f] for v, f in parts])
        remove = gone(triangles)
        offset = 0
        for key, (v, f) in zip(keys, parts, strict=True):
            mask = remove[offset : offset + len(f)]
            offset += len(f)
            if mask.any():
                kept = f[~mask]
                if len(kept):
                    remains[key] = ((v, kept), remains[key][1])
                    yield t, key, (v, kept), 0
                else:
                    del remains[key]
                    yield t, key, None, 0

    def look(frame):
        if not remains:
            return
        depth = frame.read(80, False).astype(float) / 1000
        nearest = cv2.erode(
            depth, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0
        )

        def past(tri):
            ids, v, u, d = project(tri.mean(axis=1), frame, depth.shape)
            gone = np.zeros(len(tri), bool)
            gone[ids] = (d >= 0.2) & (d <= 5) & (nearest[v, u] > d + np.maximum(0.15, 0.08 * d))
            return gone

        yield from trim(frame.time, list(remains), past)

    j = 0
    for i, (t, key, mesh, size) in enumerate(events):
        while j < len(log) and log[j].time <= t:
            yield from look(log[j])
            j += 1
        previous = live.pop(key, None)
        if previous:
            filled.grid.ravel()[previous[1]] -= 1
        affected = []
        if mesh is not None:
            v, f = mesh
            xyz = scene(v)
            box = bounds(xyz)
            keys = filled.keys(xyz[f])
            filled.grid.ravel()[keys] += 1
            live[key] = (mesh, keys, box)
            if remains:
                old = np.array([b for _, b in remains.values()])
                overlap = ((old[:, :3] <= box[3:]) & (old[:, 3:] >= box[:3])).all(axis=1)
                affected = [k for k, hit in zip(remains, overlap, strict=True) if hit]
        yield t, key, mesh, size
        if previous:
            stale = f"remain-{i}"
            oldmesh, _, oldbox = previous
            v, f = oldmesh
            kept = f[~filled.covers(scene(v[f]))]
            if len(kept):
                remains[stale] = ((v, kept), oldbox)
                yield t, stale, (v, kept), 0
                # mesh.ts retires the previous part and enforces the FIFO
                # cap before testing older remnants against the new box.
                if len(remains) > 800:
                    oldest = next(iter(remains))
                    del remains[oldest]
                    if oldest in affected:
                        affected.remove(oldest)
                    yield t, oldest, None, 0
        yield from trim(t, affected, lambda tri: filled.covers(scene(tri)))
    for frame in log[j:]:
        yield from look(frame)
