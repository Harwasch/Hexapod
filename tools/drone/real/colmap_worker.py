"""Jail-only comparison. Input is scan calibration, poses and z, then flight luma."""

import sys
from pathlib import Path

if not sys.flags.isolated or Path.cwd() != Path("/out"):
    raise SystemExit("jail only")
sys.path.insert(0, "/out/lib")
import numpy as np
import pycolmap as pc

private = sys.argv[2:] == ["private"]
if private:
    sys.path.insert(0, str(Path(__file__).parent))
    import private_selection as pick


def sift(im):
    xy, d = extractor.extract(im)
    if private:
        xy, d = pick.subset(xy, d, cap)
    return xy[:, :2], d / np.maximum(1e-9, np.linalg.norm(d, axis=1, keepdims=True))


def register(im):
    xy, d = sift(im)
    best = {}
    views = pick.shortlist(refs, signatures, d, nrefs) if private else refs
    for feats, points in views:
        if len(feats) < 2 or not len(d):
            continue
        dist = 1 - d @ feats.T
        i = dist.argmin(1)
        v = dist.min(1)
        dist[np.arange(len(i)), i] = np.inf
        for j in np.where(v < 0.64 * dist.min(1))[0]:
            # One observation per feature location even across repeated scan views.
            key = tuple(xy[j])
            if key not in best or best[key][0] > v[j]:
                best[key] = (v[j], points[i[j]])
    if len(best) >= 8:
        pose = pc.estimate_and_refine_absolute_pose(
            np.asarray(list(best)),
            np.array([x[1] for x in best.values()]),
            cam,
            options,
        )
        if pose and pose["num_inliers"] >= 8:
            return [
                len(best),
                pose["num_inliers"],
                *pose["cam_from_world"].inverse().matrix().ravel(),
            ]
    return [len(best), 0, *([0] * 12)]


options = pc.AbsolutePoseEstimationOptions()
options.ransac.max_error = 3
options.ransac.random_seed = 7
config = pc.FeatureExtractionOptions()
config.num_threads = 1
extractor = pc.Sift(config, pc.Device.cpu)
cam = pc.Camera.create_from_model_name(1, "PINHOLE", 400.0, 480, 270)
with open(sys.argv[1], "rb") as pipe:

    def read(dtype, shape):
        return np.frombuffer(
            pipe.read(int(np.prod(shape)) * np.dtype(dtype).itemsize), dtype
        ).reshape(shape)

    n, m = read("<i4", 2)
    fx, fy, cx, cy = cam.params = read("<f8", 4)
    if private:
        cap, nrefs = pick.limits(n, m)
    refs = []
    for _ in range(n):
        transform = read("<f8", (3, 4))
        xy, d = sift(read("u1", (270, 480)))
        z = read("<f4", (270, 480))
        x, y = xy.astype(int).T
        depth = z[y.clip(0, 269), x.clip(0, 479)]
        keep = (depth > 0.2) & (depth < 15)
        xyz = (
            np.column_stack(
                ((xy[:, 0] - cx) / fx, (xy[:, 1] - cy) / fy, np.ones(len(x)))
            )
            * depth[:, None]
        )
        refs.append((d[keep], xyz[keep] @ transform[:, :3].T + transform[:, 3]))
    if private:
        signatures = np.array([pick.signature(d) for d, _ in refs])
    for i in range(m):
        print("pose", i, *map(float, register(read("u1", (270, 480)))), flush=True)
