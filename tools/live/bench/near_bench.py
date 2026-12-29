"""Independent rough reference for the offline near-surface experiment."""

import argparse
import tempfile
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from bench import agreement, scan, surface
from bench.fusion_bench import Replay, archive, integrate_frame
from bench.near import NearFusion
from bench.provisional_bench import message, score
from buildup.fusion import Fusion


def _points(frame: scan.Frame, depth: np.ndarray, valid: np.ndarray) -> np.ndarray:
    y, x = np.nonzero(valid)
    z = depth[y, x]
    fx, fy, cx, cy = frame.k
    h, w = depth.shape
    xyz = np.column_stack([((x + 0.5) / w - cx) * z / fx, (cy - (y + 0.5) / h) * z / fy, -z])
    return xyz @ Rotation.from_quat(frame.pose[3:]).as_matrix().T + frame.pose[:3]


def confirmed(log: list[scan.Frame]) -> tuple[np.ndarray, np.ndarray]:
    """Native high samples with two high matches from pairwise separated cameras."""
    times = np.array([f.time for f in log])
    planes = [f.planes() for f in log]
    points, near = [], []
    for i, frame in enumerate(log):
        depth, quality = planes[i]
        valid = (depth > 0) & (quality == 2)
        xyz = _points(frame, depth, valid)
        votes: dict[int, np.ndarray] = {}
        keep = np.zeros(len(xyz), bool)
        for delay in (0.25, 0.6, 1.2, 2.4, 4.8):
            for j in (
                int(times.searchsorted(frame.time + delay)),
                int(times.searchsorted(frame.time - delay, side="right")) - 1,
            ):
                if not 0 <= j < len(log) or j in votes:
                    continue
                eye = log[j].pose[:3]
                if np.linalg.norm(eye - frame.pose[:3]) < 0.03:
                    continue
                z, conf = planes[j]
                ids, v, u, d = agreement.project(xyz, log[j], z.shape)
                match = np.zeros(len(xyz), bool)
                hit = z[v, u]
                match[ids] = (conf[v, u] == 2) & (hit > 0) & (abs(hit - d) <= 0.03)
                for k, other in votes.items():
                    if np.linalg.norm(eye - log[k].pose[:3]) >= 0.03:
                        keep |= match & other
                votes[j] = match
        points.append(xyz[keep])
        near.append(depth[valid][keep] <= 3.5)
    return np.concatenate(points), np.concatenate(near)


def reference(log: list[scan.Frame]) -> tuple[np.ndarray, np.ndarray]:
    """Union with the final journal mesh. Count each 15 mm cell once."""
    points, near = confirmed(log)
    mesh = surface.join(archive(scan.anchors(log[0].root)).parts.values())
    anchors = surface.samples(mesh)
    # Anchor geometry has no originating camera. Mark near where a native
    # high or medium near return supports the sample within the scoring radius.
    reached = np.zeros(len(anchors), bool)
    for start in range(0, len(log), 48):
        batch = []
        for frame in log[start : start + 48]:
            z, quality = frame.planes()
            batch.append(_points(frame, z, (z > 0) & (z <= 3.5) & (quality >= 1)))
        tree = cKDTree(np.concatenate(batch))
        distances, _ = tree.query(
            anchors[~reached], distance_upper_bound=np.nextafter(0.05, np.inf)
        )
        reached[~reached] = distances <= 0.05
    raw = np.floor(np.vstack((points, anchors)) / 0.015).astype("i4")
    keys, ids = np.unique(raw.view("V12"), return_inverse=True)
    reach = np.bincount(ids.ravel(), weights=np.r_[near, reached]) > 0
    return (keys.view("i4").reshape(-1, 3) + 0.5) * 0.015, reach


def run(root: Path) -> None:
    """Pin to two CPUs. Alternate first writer on the same decoded frames."""
    log = scan.frames(root)
    duration = log[-1].time + float(np.median(np.diff([f.time for f in log])))
    writers = [("default", Fusion(), Replay()), ("candidate", NearFusion(), Replay())]
    sizes = []
    for i, frame in enumerate(scan.sample(log, 5)):
        mm, sure, payload, mask = message(frame)
        sizes.append((payload, mask, payload + mask))
        for _, volume, replay in writers[:: -1 if i % 2 else 1]:
            integrate_frame(replay, volume, frame, mm, sure)
    for label, lengths in zip(("depth", "mask", "depth + mask"), np.array(sizes).T, strict=True):
        print(
            label, "B mean / p95 / max", lengths.mean(), np.percentile(lengths, 95), lengths.max()
        )

    with tempfile.TemporaryDirectory() as tmp:
        smooth = agreement.reference(log, Path(tmp) / "range.csv")
    rough = reference(log)
    for name, _, replay in writers:
        mesh = surface.join(replay.parts.values())
        print(name, "loose count / m²", *surface.loose(mesh))
        print("ms mean / p95", np.mean(replay.times), np.percentile(replay.times, 95))
        total = sum(bucket.sent for bucket in replay.seconds.values())
        peak = max((b.sent for t, b in replay.seconds.items() if t + 1 <= duration), default=0)
        print("viewer B/s mean / peak full second", total / duration, peak)
        for label, (points, near) in (("smooth", smooth), ("rough", rough)):
            print(label)
            if not len(points):
                raise ValueError("empty reference")
            score(mesh, points, near)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    cv2.setNumThreads(1)
    run(parser.parse_args().capture)
