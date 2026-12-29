"""Offline Freiburg 1 controls. Keep historical replay files unchanged.

Calibration, depth and pose conventions:
https://cvg.cit.tum.de/data/datasets/rgbd-dataset/file_formats
See real-pairs.md for attribution and input preparation.
"""

import json
from dataclasses import replace

import cv2
import numpy as np
from scipy.spatial.transform import Rotation, Slerp  # type: ignore[import-untyped]

from register import automatic as auto
from register.mesh import axes
from register.retrieval import describe, shortlist
from register.xfeat import WideXFeat, mutual
from sim.learned_pairs import DEVELOPMENT, extent
from sim.placement import DATA, TEST_VIEWS, load
from sim.real_pairs import indices

RGB = np.array([[517.3, 0, 318.6], [0, 516.5, 255.3], [0, 0, 1.0]])
CROP = RGB.copy()
CROP[1, 2] -= 60
D = np.array([0.2624, -0.9531, -0.0054, 0.0026, 1.1633])
REAL = DEVELOPMENT[8:] + [f"plant-{i}" for i in TEST_VIEWS]


def at(gt: np.ndarray, stamp: float) -> np.ndarray | None:
    j = np.searchsorted(gt[:, 0], stamp)
    if j < len(gt) and gt[j, 0] == stamp:
        pos = gt[j, 1:4]
        r = Rotation.from_quat(gt[j, 4:])
    elif 0 < j < len(gt) and gt[j, 0] - gt[j - 1, 0] <= 0.03:
        pair = gt[j - 1 : j + 1]
        t = (stamp - pair[0, 0]) / (pair[1, 0] - pair[0, 0])
        pos = (1 - t) * pair[0, 1:4] + t * pair[1, 1:4]
        r = Slerp([0.0, 1.0], Rotation.from_quat(pair[:, 4:]))(t)
    else:
        return None
    return np.r_[pos, Rotation.from_matrix(r.as_matrix() * [1, -1, -1]).as_quat()]


def lift_registered(uv: np.ndarray, z: np.ndarray, pose: np.ndarray) -> np.ndarray:
    rays = cv2.undistortPoints(uv, RGB, D)[:, 0]
    return (np.c_[rays, np.ones(len(z))] * z[:, None]) @ axes(pose).T + pose[:3]


def project_rgb(world: np.ndarray, pose: np.ndarray) -> np.ndarray:
    local = (world - pose[:3]) @ axes(pose)
    return cv2.projectPoints(local, np.zeros(3), np.zeros(3), CROP, D)[0][:, 0]


def source(world: np.ndarray, pose: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    # Invert the cached T2 tangent lifting exactly, retaining the same axial Z.
    local = (world.reshape(-1, 3) - pose[:3]) @ axes(pose)
    return local[:, :2] / local[:, 2:] * 525 + [319.5, 239.5], local[:, 2]


def calibrated(
    view: auto.View, old: np.ndarray, pose: np.ndarray, *, nominal: bool = False
) -> auto.View:
    def update(world: np.ndarray) -> np.ndarray:
        if nominal:
            return ((world - old[:3]) @ axes(old)) @ axes(pose).T + pose[:3]
        return lift_registered(*source(world, old), pose).reshape(world.shape)

    patches = view.patches
    if patches:
        patches = replace(patches, world=update(patches.world), centre=pose[:3])
    return replace(view, xyz=update(view.xyz), patches=patches)


def matches(
    view: auto.View, observations: list[tuple[np.ndarray, np.ndarray]], learned: bool
) -> tuple[list[int], np.ndarray]:
    points: dict[int, list[np.ndarray]] = {}
    for uv, desc in observations:
        if learned:
            pairs = mutual(view.descriptors, desc)
        else:
            raw = cv2.BFMatcher().knnMatch(view.descriptors, desc, k=2)
            pairs = {m.trainIdx: m.queryIdx for m, n in raw if m.distance < 0.75 * n.distance}
        for i, j in pairs.items():
            points.setdefault(j, []).append(uv[i])
    return list(points), np.array([np.median(v, axis=0) for v in points.values()])


def residuals(
    view: auto.View,
    old: np.ndarray,
    pose: np.ndarray,
    previous: np.ndarray,
    truth: np.ndarray,
    uv: np.ndarray,
    depth: np.ndarray,
) -> np.ndarray:
    src, z = source(view.xyz, old)
    nominal, _ = source(view.xyz, previous)
    near = project_rgb(lift_registered(src, z, old), previous)
    corrected = lift_registered(src, z, pose)
    pred = project_rgb(corrected, truth)
    # Flag out-of-domain projections separately. The radial polynomial outside
    # the sensor has no physical interpretation.
    local = (corrected - truth[:3]) @ axes(truth)
    front = (local[:, 2] > 0) & (np.linalg.norm(local[:, :2], axis=1) < 0.8 * local[:, 2])
    ros_world = ((view.xyz - old[:3]) @ axes(old)) @ axes(pose).T + pose[:3]
    interpolated, _ = source(ros_world, truth)
    # Independent two-image consensus, without depth or either ground truth pose.
    a = cv2.undistortPoints(src, RGB, D, P=RGB)[:, 0]
    b = cv2.undistortPoints(uv, CROP, D, P=CROP)[:, 0]
    keep = np.zeros(len(src), bool)
    if len(src) >= 16:
        _, mask = cv2.findFundamentalMat(a, b, cv2.USAC_MAGSAC, 1.5, 0.999, 5000)
        if mask is not None and mask.sum() >= 12:
            keep = mask.ravel() > 0
    # The component perpendicular to the epipolar line cannot be fixed by depth.
    origin = (pose[:3] - truth[:3]) @ axes(truth)
    rays = np.c_[(a - RGB[:2, 2]) / np.diag(RGB)[:2], np.ones(len(a))] @ axes(pose).T @ axes(truth)
    line = np.cross(origin, rays) @ np.linalg.inv(CROP)
    perp = abs((line * np.c_[b, np.ones(len(b))]).sum(1)) / np.linalg.norm(line[:, :2], axis=1)
    x, y = np.rint(src).astype(int).T
    raw = depth[y, x] / 5000
    native = project_rgb(lift_registered(src, raw, pose), truth)

    def err(xy: np.ndarray) -> np.ndarray:
        return np.linalg.norm(xy - uv, axis=1)

    return np.c_[
        uv,
        keep & front,
        err(nominal - [0, 60]),
        err(near),
        np.where(front, err(pred), np.nan),
        perp,
        np.where(raw > 0, err(native), np.nan),
        np.where(raw > 0, abs(z - raw) * 1000, np.nan),
        err(interpolated - [0, 60]),
        np.linalg.norm(near - pred, axis=1),
    ]


def prepare(
    name: str, model: WideXFeat | None = None, audit: bool = False, *, nominal: bool = False
) -> tuple[list[auto.View], np.ndarray, np.ndarray]:
    if name not in REAL or (model and name.startswith("plant")):
        raise ValueError("Only the named public controls")
    frames, previous, samples = load(name)
    scene, num = name.split("-")
    folder = DATA / f"rgbd_dataset_freiburg1_{scene}"
    rgb = np.loadtxt(folder / "rgb.txt", usecols=0)
    depth = np.loadtxt(folder / "depth.txt", dtype=str)
    gt = np.loadtxt(folder / "groundtruth.txt")
    refs = (
        [i for i in range(30, 600, 23) if min(abs(i - j) for j in TEST_VIEWS) > 22]
        if scene == "plant"
        else indices(600)[0]
    )
    assert len(refs) == len(frames)
    ids = np.array([*refs, int(num)])
    ts = rgb[ids]
    delta = depth[:, 0].astype(float)[None, :] - ts[:, None]
    rows = abs(delta).argmin(axis=1)
    lag = delta[np.arange(len(ts)), rows]
    assert abs(lag).max() <= 0.020 and len(np.unique(rows)) == len(rows)
    truth = at(gt, ts[-1])
    assert truth is not None
    selected = shortlist({i: describe(f.rgb) for i, f in enumerate(frames)}, samples[0])
    views = []
    stats = []
    if audit:
        observations = [(model or auto.sift)(s, auto.camera_mask(s, True)) for s in samples]
    for i in selected:
        pose = at(gt, ts[i])
        frame = frames[i]
        if pose is None:
            continue
        view = auto.reference(frame, robust_depth=True, learned=model)
        if not view:
            continue
        views.append(calibrated(view, frame.pose, pose, nominal=nominal))
        if audit:
            idx, uv = matches(view, observations[:1] if model else observations, bool(model))
            if idx:
                raw = cv2.imread(str(folder / depth[rows[i], 1]), cv2.IMREAD_UNCHANGED)
                assert raw is not None
                stats.append(
                    residuals(
                        replace(view, xyz=view.xyz[idx]), frame.pose, pose, previous, truth, uv, raw
                    )
                )
    if audit:
        data = np.concatenate(stats)
        good = data[data[:, 2] > 0]

        def quant(x: np.ndarray) -> list:
            return np.nanpercentile(x, [50, 90], axis=0).T.round(2).tolist()

        print(
            json.dumps(
                {
                    "name": name,
                    "model": bool(model),
                    "lag": [lag[-1] * 1000, max(abs(lag)) * 1000],
                    "skipped": [int(ids[i]) for i, t in enumerate(ts) if at(gt, t) is None],
                    "views": len(views),
                    "n": len(data),
                    "valid": int(np.isfinite(data[:, 5]).sum()),
                    "consensus": len(good),
                    "all": quant(data[:, 3:6]),
                    "good": quant(good[:, 3:]),
                    "counts": (data[:, 3:6] < 5).sum(0).tolist(),
                    "tight": int((data[:, 5] < 2).sum()),
                    "unique": [extent([data[data[:, k] < 5, :2]]) for k in [3, 5]],
                }
            ),
            flush=True,
        )
    return views, truth, samples


if __name__ == "__main__":
    cv2.setNumThreads(1)
    for case in REAL:
        prepare(case, audit=True)
    learned = WideXFeat(DATA)
    for case in REAL[:6]:
        prepare(case, learned, True)
