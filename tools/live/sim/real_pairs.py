"""Public RGB-D controls. Ground truth is used only for labels and scoring."""

import argparse
import json

import cv2
import numpy as np

from buildup.geometry import Frame
from register.automatic import camera_mask, reference, sift
from register.mesh import axes
from register.retrieval import describe, shortlist
from sim.placement import (
    DATA,
    PUBLIC,
    TEST_VIEWS,
    capture,
    load,
    public_files,
    save,
    tum_frame,
    video,
)


def visible(pose: np.ndarray, depth: np.ndarray) -> np.ndarray:
    # The query is the centre 360 rows of 640x480. Sample one point per native T2 cell.
    y, x = np.mgrid[15:105, :160]
    z = depth[y, x].astype(float) / 1000
    keep = z > 0
    rays = np.dstack(((4 * x + 1.5 - 319.5) / 525, (4 * y + 1.5 - 239.5) / 525, np.ones_like(z)))
    return (rays[keep] * z[keep, None]) @ axes(pose).T + pose[:3]


def overlap(frames: list[Frame], xyz: np.ndarray) -> tuple[float, np.ndarray]:
    hits = np.zeros(len(xyz), bool)
    errors = []
    for frame in frames:
        local = (xyz - frame.pose[:3]) @ axes(frame.pose)
        uv = local[:, :2] / np.maximum(local[:, 2:], 1e-6) * frame.k[:2] + frame.k[2:]
        ids = (local[:, 2] > 0) & ((uv >= 0) & (uv < 1)).all(axis=1)
        x, y = (uv[ids] * frame.depth.shape[::-1]).astype(int).T
        observed = frame.depth[y, x] * 0.001
        delta = abs(observed - local[ids, 2])
        hits[ids] |= (observed > 0) & (delta < 0.075)
        errors.append(delta[observed > 0])
    return (float(hits.mean()) if len(hits) else 0.0), np.concatenate(errors)


def agreement(xyz: np.ndarray, uv: np.ndarray, pose: np.ndarray) -> tuple[int, int, float]:
    local = (xyz - pose[:3]) @ axes(pose)
    projected = local[:, :2] / np.maximum(local[:, 2:], 1e-6) * 525 + [319.5, 179.5]
    residual = np.linalg.norm(projected - uv, axis=1)
    residual[local[:, 2] <= 0] = np.inf
    keep = residual < 5
    area = cv2.contourArea(cv2.convexHull(uv[keep].astype(np.float32))) if keep.sum() >= 3 else 0
    return int((residual < 2).sum()), int(keep.sum()), round(area / 2304, 2)


def indices(end: int) -> tuple[list[int], list[int]]:
    held = [int(end * j) for j in (0.19, 0.49, 0.81)]
    refs = [i for i in range(15, end, 19) if min(abs(i - j) for j in held) > 8]
    return refs, held


def prepare(scene: str, extract: bool = False) -> list[int]:
    folder = DATA / f"rgbd_dataset_freiburg1_{scene}"
    if extract:
        public_files(scene, folder, {"groundtruth.txt", "rgb.txt", "depth.txt"})
    rgb = np.loadtxt(folder / "rgb.txt", dtype=str)
    refs, held = indices(min(len(rgb) - 15, 600))
    if extract:
        depth = np.loadtxt(folder / "depth.txt", dtype=str)
        files = set()
        for i in [*refs, *held]:
            j = np.argmin(abs(depth[:, 0].astype(float) - float(rgb[i, 0])))
            files.update([str(rgb[i, 1]), str(depth[j, 1])])
        public_files(scene, folder, files)
    save(scene, [tum_frame(folder, i) for i in refs])
    for i in held:
        fixed = tum_frame(folder, i)
        capture(f"{scene}-{i}", fixed.pose, video(fixed.rgb[60:420], i + 18950, "desk"))
    return held


def summary(scene: str, index: int, features: bool) -> dict:
    name = f"{scene}-{index}"
    frames, truth, samples = load(name)
    fixed = tum_frame(DATA / f"rgbd_dataset_freiburg1_{scene}", index)
    xyz = visible(truth, fixed.depth)
    fraction, delta = overlap(frames, xyz)
    full = fraction * len(xyz) / 14400
    # This label is independent of both feature extraction and localization.
    result = {
        "case": name,
        "observed_pct": round(full * 100, 1),
        "valid_pct": round(fraction * 100, 1),
        "person": bool(fraction >= 0.5 and full >= 0.25),
        "consistent_mm": round(float(np.median(delta[delta < 0.075]) * 1000), 1)
        if (delta < 0.075).any()
        else None,
        "median_mm": round(float(np.median(delta) * 1000), 1) if len(delta) else None,
    }
    if not features:
        return result
    selected = shortlist({i: describe(f.rgb) for i, f in enumerate(frames)}, samples[0])
    observations = [sift(img, camera_mask(img, True)) for img in samples]
    matches = []
    for i in selected:
        ref = reference(frames[i], robust_depth=True, fixed=False)
        if not ref:
            continue
        points: dict[int, list[np.ndarray]] = {}
        for uv, desc in observations:
            pairs = cv2.BFMatcher().knnMatch(ref.descriptors, desc, k=2)
            for k, j in {
                m.trainIdx: m.queryIdx for m, n in pairs if m.distance < 0.75 * n.distance
            }.items():
                points.setdefault(j, []).append(uv[k])
        if points:
            xy = np.array([np.median(v, axis=0) for v in points.values()])
            matches.append((len(xy), *agreement(ref.xyz[list(points)], xy, truth)))
    result["best"] = max(matches, key=lambda x: x[2], default=None)
    result["total"] = np.sum(matches, axis=0)[:3].tolist() if matches else []
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scenes", nargs="+")
    parser.add_argument("--extract", action="store_true")
    parser.add_argument("--matches", action="store_true")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    for scene in args.scenes:
        held = list(TEST_VIEWS) if scene in PUBLIC else prepare(scene, args.extract)
        for i in held:
            print(json.dumps(summary(scene, i, args.matches)), flush=True)
