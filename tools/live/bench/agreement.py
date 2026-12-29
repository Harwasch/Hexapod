"""Independent multi-view reference and repeatability by source confidence."""

from __future__ import annotations

import csv
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from bench.scan import Frame


def project(points: np.ndarray, frame: Frame, shape: tuple[int, int]):
    h, w = shape
    fx, fy, cx, cy = frame.k
    q = (points - frame.pose[:3]) @ Rotation.from_quat(frame.pose[3:]).as_matrix()
    d = -q[:, 2]
    u = (cx + fx * q[:, 0] / np.maximum(0.01, d)) * w
    v = (cy - fy * q[:, 1] / np.maximum(0.01, d)) * h
    inside = (d > 0) & (u >= 0) & (v >= 0) & (u < w) & (v < h)
    return np.flatnonzero(inside), v[inside].astype(int), u[inside].astype(int), d[inside]


def measure(log: list[Frame], path: Path) -> np.ndarray:
    return reference(log, path)[0]


def reference(log: list[Frame], path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Return reference centres and whether each has a qualifying source within 3.5 m."""
    # Keep raw float depths at native resolution, including beyond the live cutoff.
    planes = [f.planes() for f in log]
    kernel = np.ones((3, 3), np.uint8)
    smooth = [
        (cv2.dilate(z, kernel) - cv2.erode(z, kernel) < 0.1) & (cv2.erode(z, kernel) > 0)
        for z, _ in planes
    ]
    counts = np.zeros((132 * 3, 5), np.int64)
    cells, reach = [], []
    times = np.array([f.time for f in log])
    for i, frame in enumerate(log):
        depth, conf = planes[i]
        y, x = np.nonzero(depth)
        z = depth[y, x]
        fx, fy, cx, cy = frame.k
        h, w = depth.shape
        xyz = np.column_stack([((x + 0.5) / w - cx) * z / fx, (cy - (y + 0.5) / h) * z / fy, -z])
        points = xyz @ Rotation.from_quat(frame.pose[3:]).as_matrix().T + frame.pose[:3]
        bins = (z * 2).astype(int) * 3 + conf[y, x]
        stable = smooth[i][y, x]
        counts[:, 0] += np.bincount(bins, minlength=len(counts))
        votes = np.zeros(len(z), np.uint8)
        # A translated pair for the range experiment. Many frames are
        # slow pans, so allow smaller baselines in the offline reference.
        partner = int(times.searchsorted(frame.time + 0.25))
        while partner < len(log) and np.linalg.norm(log[partner].pose[:3] - frame.pose[:3]) < 0.05:
            partner += 1
        if partner == len(log) or times[partner] - frame.time > 0.55:
            partner = -1
        targets = set()
        for delay in (0.25, -0.25, 0.6, -0.6, 1.2, -1.2):
            j = int(
                times.searchsorted(frame.time + delay, side="left" if delay > 0 else "right")
            ) - int(delay < 0)
            if 0 <= j < len(log) and np.linalg.norm(log[j].pose[:3] - frame.pose[:3]) >= 0.005:
                targets.add(j)
        for j in targets | ({partner} if partner >= 0 else set()):
            target, quality = planes[j]
            ids, v, u, d = project(points, log[j], target.shape)
            hit = target[v, u]
            error = abs(hit - d)
            clear = stable[ids] & smooth[j][v, u]
            if j == partner:
                for col, keep in enumerate(
                    [hit > 0, (hit > 0) & (error <= 0.05), clear, clear & (error <= 0.05)], 1
                ):
                    counts[:, col] += np.bincount(bins[ids[keep]], minlength=len(counts))
            if j in targets:
                votes[ids[clear & (quality[v, u] == 2) & (error <= 0.03)]] += 1
        keep = (conf[y, x] == 2) & (votes >= 2)
        # One representative per 15 mm cell regardless of dwell time.
        reach.append(z[keep] <= 3.5)
        cells.append(np.floor(points[keep] / 0.015).astype("i4"))
    with path.open("w") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "near_m",
                "far_m_exclusive",
                "confidence",
                "returns",
                "paired",
                "paired_within_50mm",
                "smooth",
                "smooth_within_50mm",
            ]
        )
        for i, row in enumerate(counts):
            if row[0]:
                writer.writerow([i // 3 / 2, (i // 3 + 1) / 2, i % 3, *row])
    raw = np.concatenate(cells)
    keys, ids = np.unique(raw.view("V12"), return_inverse=True)
    near = np.bincount(ids.ravel(), weights=np.concatenate(reach)) > 0
    return (keys.view("i4").reshape(-1, 3) + 0.5) * 0.015, near
