"""Offline comparison of finished geometry. Never feeds a pose back into the place."""

import argparse
import itertools
import json
import math
import multiprocessing
from dataclasses import replace
from time import perf_counter
from unittest.mock import patch

import cv2
import numpy as np
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation, Slerp  # type: ignore[import-untyped]

from buildup.geometry import Frame
from sim import joint

solve, live = joint.joint_solve, joint.relocalize
FLIP = solve.FLIP
DEV = [("ordinary", 50101), ("repeated", 50102), ("moved", 50103)]
ROOMS = [(name, 51101 + 100 * i + j) for i, name in enumerate(joint.KINDS[:4]) for j in range(3)]
SHAPES = [(0, False)] + list(itertools.product((10, 20, 30, 50), (False, True)))
PUBLIC = list(itertools.combinations(joint.TUM[:4], 2))


def apply(poses, points):
    return (poses[..., :3, :3] @ points[..., None])[..., 0] + poses[..., :3, 3]


def voxels(points, size=0.02):
    x, y, z = np.floor(points.T / size).astype(np.int64)
    _, ids, count = np.unique((x * 65536 + y) * 65536 + z, return_inverse=True, return_counts=True)
    means = np.column_stack([np.bincount(ids, v) / count for v in points.T])
    return means, ids


def lift(z, k, source=None):
    h, w = z.shape
    y, x = np.nonzero((z >= 0.15) & (z <= 10))
    uv = (np.column_stack((x, y)) + 0.5) / (w, h)
    if source:
        # The simulator takes nearest pixel centres, including on even strides.
        px, py = (
            cv2.resize(
                np.arange(length, dtype=np.float32)[None],
                (size, 1),
                interpolation=cv2.INTER_NEAREST_EXACT,
            )[0]
            for length, size in zip(source, (w, h), strict=True)
        )
        uv = (np.column_stack((px[x], py[y])) + 0.5) / source
    rays = np.column_stack(((uv - k[2:]) / k[:2], np.ones(len(uv))))
    return rays * z[y, x, None]


def room(name, seed, visit):
    boxes, clean = [], []
    case = joint.Case(name, seed, 40)
    original, sensor = joint.baseline, joint.returns

    def capture(*args, **kw):
        boxes.extend(kw["boxes"])
        return original(*args, **kw)

    def sample(mm, rgb, rng):
        clean.append(mm / 1000)
        return sensor(mm, rgb, rng)

    rng = np.random.default_rng([seed, visit])
    with patch.object(joint, "baseline", capture), patch.object(joint, "returns", sample):
        images = list(joint.simulate(case, visit, rng, []))
    return images, boxes, clean


def freiburg(name):
    root = joint.DATA / f"rgbd_dataset_freiburg1_{name}"
    gt = np.loadtxt(root / "groundtruth.txt")
    depth = sorted((root / "depth").glob("*.png"))
    stamps = np.array([float(path.stem) for path in depth])
    pairs = []
    for path in sorted((root / "rgb").glob("*.png")):
        t = float(path.stem)
        j = int(np.argmin(abs(stamps - t)))
        i = np.searchsorted(gt[:, 0], t)
        if 0 < i < len(gt) and gt[i, 0] - gt[i - 1, 0] <= 0.03 and abs(stamps[j] - t) <= 1 / 30:
            pairs.append((path, j, t, i))
    survey = pairs[2::5]
    train = [p for i, p in enumerate(pairs) if i % 5 != 2]
    train = [
        train[i] for i in np.linspace(0, len(train) - 1, min(len(train), 40)).round().astype(int)
    ]
    k = np.array([[517.3, 0, 318.6], [0, 516.5, 255.3], [0, 0, 1]])
    lens = np.array([517.3, 516.5, 319.1, 255.8]) / [640, 480, 640, 480]
    dist = np.array([0.2624, -0.9531, -0.0054, 0.0026, 1.1633])
    maps = cv2.initUndistortRectifyMap(k, dist, None, k, (640, 480), cv2.CV_32FC1)
    turn = Rotation.from_euler("x", -90, degrees=True).as_matrix()
    rotation = Slerp(gt[:, 0], Rotation.from_quat(gt[:, 4:]))
    images, held = [], []
    seen = {j for _, j, _, _ in train}
    for path, j, t, i in train + survey:
        pose = np.eye(4)
        pose[:3, :3] = turn @ rotation(t).as_matrix()
        a, b = gt[i - 1 : i + 1]
        pose[:3, 3] = turn @ (a[1:4] + (t - a[0]) / (b[0] - a[0]) * (b[1:4] - a[1:4]))
        z = cv2.remap(cv2.imread(str(depth[j]), -1), *maps, cv2.INTER_NEAREST)
        if len(images) >= len(train):
            if j not in seen:
                held.append(live.apply(pose, lift(z / 5000, lens)[::16]))
            continue
        rgb = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
        rgb = cv2.remap(rgb, *maps, cv2.INTER_LINEAR)
        grid = cv2.resize(z, (160, 120), interpolation=cv2.INTER_NEAREST_EXACT) // 5
        images.append((pose @ FLIP, rgb, grid, lens, abs(stamps[j] - t)))
    return images, [], np.concatenate(held)


def reported(truth, seed, visit, mm, curved):
    rng = np.random.default_rng([seed, visit, 5])
    frame = joint.place_graph.at(rng.uniform(-3, 3, 3), rng.uniform(-math.pi, math.pi))
    angle = rng.uniform(-math.pi, math.pi)
    u = np.array([math.cos(angle), 0, math.sin(angle)])
    t = np.linspace(0, 1, len(truth))
    offset = t[:, None] * u
    if curved:
        offset += 0.5 * np.sin(math.pi * t[:, None]) * np.cross(u, [0, 1, 0])
    walk = truth.copy()
    walk[:, :3, 3] += offset * mm / 1000 + rng.normal(0, 0.002, offset.shape)
    yaw = t * mm * 0.005 * rng.choice([-1, 1])
    walk[:, :3, :3] = (
        Rotation.from_euler("y", yaw[:, None], degrees=True).as_matrix() @ truth[:, :3, :3]
    )
    return frame @ walk, frame


def matches(features, split, poses, lens):
    # Split even/odd for within-visit retrieval, old/new for inter-visit retrieval.
    raw = solve._pairs(features, list(split[0]), list(split[1]), math.inf)
    world = apply(poses[raw.camera], raw.xyz)
    raw = replace(raw, xyz=world)
    d, px = solve.joint_check.errors(raw, poses, lens, np.eye(4))
    keep = (raw.depth.min(1) > 0) & (d <= live.AGREE_M) & (px <= 96)
    # Bound the influence of a highly textured pair without losing cameras.
    chosen = []
    groups = {}
    for i in np.flatnonzero(keep):
        groups.setdefault(tuple(raw.camera[i]), []).append(i)
    for group in groups.values():
        chosen.extend(group[:: math.ceil(len(group) / 32)])
    return raw.take(np.array(chosen, int))


def combine(parts):
    return solve.Matches(
        *(
            np.concatenate([getattr(p, key) for p in parts])
            for key in ("camera", "uv", "depth", "xyz")
        )
    )


def adjust(data, initial, lens, split):
    n = len(initial)
    anchor = np.arange(n if split is None else split)
    links = np.arange(n - 1)
    if split is not None:
        links = links[links != split - 1]
    blocks = [
        np.arange(start, min(start + 2000, len(data.camera)))
        for start in range(0, len(data.camera), 2000)
    ]
    return solve._schur(data, data.camera, initial, lens, anchor, links, blocks, math.inf)


def estimates(scans, poses, n):
    start = perf_counter()
    placement, _, fits = joint.live(scans)
    reason = "automatic"
    if placement is None:
        reason = "candidate" if fits else "no fit"
        placement = joint.place_graph.flatten(fits[-1].transform) if fits else np.eye(4)
    rigid = poses.copy()
    rigid[n:] = placement @ poses[n:]
    live_time = perf_counter() - start
    failures = []
    start = perf_counter()
    features, lens = zip(*[solve._features(p, np.eye(4), False, False) for s in scans for p in s])
    for feature in features:
        # Same integer-valued SIFT descriptors, OpenCV's faster float L2 path.
        feature.desc = feature.desc.astype(np.float32)
    lens = np.array(lens)
    own = []
    for begin, end in ((0, n), (n, len(poses))):
        own.append(matches(features, (range(begin, end, 2), range(begin + 1, end, 2)), poses, lens))
    common = perf_counter() - start
    # S does not see a cross-visit match or a placement until both walks are frozen.
    start = perf_counter()
    single = poses.copy()
    for i, (b, e) in enumerate(((0, n), (n, len(poses)))):
        part = replace(own[i], camera=own[i].camera - b)
        try:
            single[b:e] = adjust(part, poses[b:e], lens[b:e], None)
        except ValueError as error:
            failures.append(f"S{i} {error}")
    single_time = perf_counter() - start
    start = perf_counter()
    cross = matches(features, (range(n), range(n, len(poses))), rigid, lens)
    common += perf_counter() - start
    start = perf_counter()
    single[n:] = placement @ single[n:]
    if len(cross.camera) >= 12:
        a, b = apply(
            single[cross.camera], apply(np.linalg.inv(rigid)[cross.camera], cross.xyz)
        ).transpose(1, 0, 2)

        def residual(x):
            return (live.apply(joint.place_graph.at(x[:3], x[3]), b) - a).ravel()

        x = least_squares(residual, np.zeros(4), loss="soft_l1", f_scale=0.015).x
        single[n:] = joint.place_graph.at(x[:3], x[3]) @ single[n:]
    else:
        failures.append("S insufficient cross support")
    single_time += perf_counter() - start
    start = perf_counter()
    try:
        if len(cross.camera) < 12:
            raise ValueError("insufficient cross support")
        new = replace(
            own[1], xyz=live.apply(placement, own[1].xyz.reshape(-1, 3)).reshape(own[1].xyz.shape)
        )
        both = adjust(combine([own[0], new, cross]), rigid, lens, n)
    except ValueError as error:
        failures.append(f"J {error}")
        both = rigid
    joint_time = perf_counter() - start
    return [rigid, single, both], reason, failures, [live_time, common, single_time, joint_time]


def surface(points, boxes):
    """Exact unsigned distance to the closest face of any oriented box."""
    x, y, z = points.T
    best = np.full(len(x), np.inf)
    for box in boxes:
        (cx, cy, cz), (w, h, d) = box.center, np.array(box.size) / 2
        s, c = math.sin(box.yaw), math.cos(box.yaw)
        dy = abs(y - cy) - h
        ids = np.flatnonzero(
            (dy < best) & (abs(x - cx) < w + d + best) & (abs(z - cz) < w + d + best)
        )
        a, b = x[ids] - cx, z[ids] - cz
        q = np.stack((abs(c * a - s * b) - w, dy[ids], abs(s * a + c * b) - d))
        outside = np.sqrt((np.maximum(0, q) ** 2).sum(0))
        best[ids] = np.minimum(best[ids], outside - np.minimum(0, q.max(0)))
    return best


def wall_regions(points, origin, survey, public):
    # Identify the same physical rays for all four methods, before measuring thickness.
    grid = points if not public else survey
    labels = np.floor(grid / 0.25).astype(int)
    if public:
        keys, ids, count = np.unique(labels, axis=0, return_counts=True, return_inverse=True)
        groups = np.split(np.argsort(ids), np.cumsum(count)[:-1])
        candidates = {}
        for key, group in zip(keys, groups, strict=True):
            if len(group) < 40:
                continue
            p = grid[group] - grid[group].mean(0)
            values, vectors = np.linalg.eigh(p.T @ p / len(p))
            normal = vectors[:, 0]
            if values[1] > 0.02**2 and np.percentile(abs(p @ normal), 95) < 0.0075:
                candidates[tuple(key)] = normal
        labels = np.floor(points / 0.25).astype(int)
    else:
        # Rear face at z = -2.76, excluding the furniture in front of it.
        labels[:, 2] = 0
        labels[abs(points[:, 2] + 2.76) > 0.008, 2] = 1
    keys, ids, count = np.unique(labels, axis=0, return_counts=True, return_inverse=True)
    regions = []
    for key, group in zip(keys, np.split(np.argsort(ids), np.cumsum(count)[:-1]), strict=True):
        normal = (
            candidates.get(tuple(key)) if public else (np.array([0, 0, 1]) if key[2] == 0 else None)
        )
        if normal is not None and np.bincount(origin[group], minlength=2).min() >= 10:
            regions.append((group, normal))
    return regions


def experiment(job):
    name, seed, mm, curve = job
    public = isinstance(name, tuple)
    samples = [freiburg(name[i]) if public else room(name, seed, i) for i in (0, 1)]
    poses, scans, ground, rays, frames, surveys, walls, offsets = [], [], [], [], [], [], [], []
    for i, (images, boxes, clean) in enumerate(samples):
        truth = np.array([row[0] @ FLIP for row in images])
        path, frame = reported(truth, seed, i, mm, curve)
        photos, seen = [], []
        for j, (_, rgb, grid, k, clock) in enumerate(images):
            pose = live.pose_of(path[j] @ FLIP)
            photos.append(
                solve.Photo(
                    pose, Frame("test", j, np.array(pose), k, grid, rgb).patch(), True, True
                )
            )
            rays.append(lift(grid / 1000, k))
            if public:
                offsets.append(clock)
                walls.append(live.apply(truth[j], rays[-1]))
            else:
                xyz = live.apply(truth[j], lift(clean[j], k, (640, 360)))
                seen.append(xyz)
                valid = (clean[j] >= 0.15) & (clean[j] <= 10)
                walls.append(xyz[(grid[valid] >= 150) & (grid[valid] <= 10000)])
        surveys.append(clean if public else np.concatenate(seen))
        poses.extend(path)
        ground.extend(truth)
        frames.append(frame)
        scans.append(photos)
    n = len(scans[0])
    positions, source, failed, seconds = estimates(scans, np.array(poses), n)
    # All comparisons below use just the known founding frame. No fit to the survey.
    truth = np.array(ground)
    methods = [np.linalg.inv(frames[0]) @ p for p in positions] + [truth]
    owner = np.repeat(np.arange(len(rays)), [len(v) for v in rays])
    assert len(owner) == sum(map(len, walls))
    survey = voxels(np.concatenate(surveys), 0.01)[0]
    regions = wall_regions(np.concatenate(walls), (owner >= n).astype(int), survey, public)
    targets = [*surveys, survey] if public else [samples[0][1], samples[1][1]]
    targets = [cKDTree(t) for t in targets] if public else [*targets, targets[0] + targets[1]]
    values = {}
    for label, cameras in zip("LSJT", methods, strict=True):
        distances = np.linalg.norm(cameras[n:, :3, 3] - truth[n:, :3, 3], axis=1)
        result = [*np.percentile(distances, [50, 95])]
        cloud = np.concatenate(
            [live.apply(camera, pts) for camera, pts in zip(cameras, rays, strict=True)]
        )
        for points, target in zip(
            (cloud[owner < n], cloud[owner >= n], cloud), targets, strict=True
        ):
            fused, ids = voxels(points)
            error = target.query(fused)[0] if public else surface(fused, target)
            result.extend(np.percentile(error, [50, 95]))
        cover = (cKDTree(fused).query(survey, distance_upper_bound=0.02)[0] <= 0.02).mean()
        widths = [
            np.ptp(np.percentile(fused[np.unique(ids[group])] @ normal, [5, 95]))
            for group, normal in regions
        ]
        values[label] = [
            *np.multiply(result, 1000),
            100 * cover,
            float(np.median(widths) * 1000) if widths else None,
        ]
    return {
        "name": name,
        "seed": seed,
        "mm": mm,
        "curve": curve,
        "n": list(map(len, scans)),
        "source": source,
        "failed": failed,
        "regions": len(regions),
        "skew": max(offsets, default=0) * 1000,
        "seconds": seconds,
        "values": values,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["dev", "final"])
    args = parser.parse_args()
    jobs: list[tuple[str | tuple[str, str], int, int, bool]] = [
        (name, seed, mm, curve) for name, seed in ROOMS for mm, curve in SHAPES
    ]
    jobs += [(pair, 51501 + i, 30, True) for i, pair in enumerate(PUBLIC)]
    if args.split == "dev":
        jobs = [(name, seed, 30, True) for name, seed in DEV] + [
            ("ordinary", 50101, 0, False),
            (("plant", "plant"), 50104, 30, True),
            ("sparse", 50105, 30, True),
        ]
    with multiprocessing.get_context("fork").Pool(4, maxtasksperchild=1) as pool:
        for result in pool.imap_unordered(experiment, jobs):
            print(json.dumps(result, allow_nan=False), flush=True)
