"""Two optical channels on disjoint decoded pixels and disjoint scan samples."""

import io
import subprocess

import cv2
import numpy as np
from scipy.spatial.transform import Rotation as R

FLIP = np.array([1, -1, -1])
EDGE = 112
SCAN_EDGE = 160


def partition(images, proof):
    out = images.copy()
    x = np.arange(480)
    edge = (x < EDGE) | (x >= 480 - EDGE)
    out[..., edge != proof] = 128
    return out


def key_part(key, proof):
    # Keep both optical channels in every view, including sparse scans.
    out = bytearray(key)
    a = 640 * 480
    cols = (np.arange(640) < SCAN_EDGE) | (np.arange(640) >= 640 - SCAN_EDGE)
    np.frombuffer(out, np.uint8, a, 64).reshape(480, 640)[:, cols != proof] = 128
    np.frombuffer(out, "<f4", a, 64 + a).reshape(480, 640)[:, cols != proof] = 0
    return out


def proposals(binary, keys, images, lenses, control=False, sigma=0.02):
    # No packet information crosses.
    if not control:
        keys = [key_part(key, False) for key in keys]
        images = partition(images, False)
    data = io.BytesIO()
    data.write(
        np.array(
            [480, 270, len(keys), len(images), 0, sigma, *lenses[0], *lenses[1]], "<f8"
        ).tobytes()
    )
    for key in keys:
        data.write(key)
    for frame in images:
        data.write(bytes(80))
        data.write(frame)
    lines = (
        subprocess.check_output([binary], input=data.getvalue()).decode().splitlines()
    )
    assert lines[-1] == f"end {len(images)}"
    # xyz, xyzw, position limit
    out = np.full((len(images), 8), np.nan)
    for line in lines[:-1]:
        _, i, limit, *pose = line.split()
        out[int(i)] = [*pose, limit]
    return out


def lens(k, w, h):
    fx, fy, cx, cy = k
    return np.array([[fx * w, 0, cx * w - 0.5], [0, fy * h, cy * h - 0.5], [0, 0, 1.0]])


def features(image, count):
    keys, desc = cv2.SIFT_create(
        nfeatures=count, contrastThreshold=0.025
    ).detectAndCompute(image, None)
    if not len(keys):
        return np.empty((0, 2)), np.empty((0, 128), np.float32)
    return np.array([k.pt for k in keys]), desc


def reference(key, k):
    raw = np.frombuffer(key, "<f8", 8)
    a = 640 * 480
    img = np.frombuffer(key, np.uint8, a, 64).reshape(480, 640)
    depth = np.frombuffer(key, "<f4", a, 64 + a).reshape(480, 640)
    # Match the flight's sampling pitch. No interpolation crosses from the
    # other half of the split because its pixels are already masked.
    uv, d = features(cv2.resize(img, (480, 360), interpolation=cv2.INTER_AREA), 800)
    uv = (uv + 0.5) * (4 / 3) - 0.5
    x, y = np.rint(uv).astype(int).T
    z = depth[y, x]
    lo = cv2.erode(depth, np.ones((3, 3), np.uint8))[y, x]
    hi = cv2.dilate(depth, np.ones((3, 3), np.uint8))[y, x]
    valid = (z > 0.2) & (z < 15) & (hi - lo < 0.05 * z)
    local = (np.c_[uv, np.ones(len(x))] @ np.linalg.inv(k).T) * z[:, None]
    r = R.from_quat(raw[4:]).as_matrix()
    points = (local[valid] * FLIP) @ r.T + raw[1:4]
    return points, d[valid], raw[1:4], r


def matches(view, uv, d):
    xyz, ref, _, _ = view
    # Retain multiple neighbours even on ties. Do not apply a ratio filter
    # to the points used to score a rival location.
    pairs = cv2.BFMatcher().knnMatch(d, ref, k=min(8, len(ref)))
    nearest = []
    all_pairs = []
    for group in pairs:
        if not group or group[0].distance > 300:
            continue
        a = group[0]
        if len(group) > 1 and a.distance < 0.86 * group[1].distance:
            nearest.append((a.queryIdx, a.trainIdx))
        all_pairs.extend(
            (b.queryIdx, b.trainIdx)
            for b in group
            if b.distance <= min(320, a.distance * 1.35 + 24)
        )

    def unpack(ids):
        i, j = np.asarray(ids, int).reshape(-1, 2).T
        return xyz[j], uv[i]

    return unpack(nearest), unpack(all_pairs)


def hypotheses(x, u, k):
    for _ in range(2):
        if len(x) < 6:
            return
        ok, rv, t, ids = cv2.solvePnPRansac(
            x,
            u,
            k,
            None,
            iterationsCount=120,
            reprojectionError=3.0,
            flags=cv2.SOLVEPNP_AP3P,
        )
        if not ok or len(ids) < 6 or not np.isfinite(rv.sum() + t.sum()):
            return
        r = cv2.Rodrigues(rv)[0].T
        p = -r @ t[:, 0]
        if np.linalg.norm(p) < 1000:
            yield p, r * FLIP
        # Look again for a different place within this same key.
        x, u = np.delete(x, ids.ravel(), 0), np.delete(u, ids.ravel(), 0)


def inliers(p, r, k, x, u):
    local = ((x - p) @ r) * FLIP
    project = local @ k.T
    good = (local[:, 2] > 0.15) & (
        np.linalg.norm(project[:, :2] - project[:, 2:] * u, axis=1) < 4 * local[:, 2]
    )
    return good


def cells(u, size):
    x, y = (u // size).astype(int).T
    return y * 480 + x


def support(p, r, k, pairs):
    # One vote per 8x8 image bin, irrespective of descriptor multiplicity
    # or how many times a phone operator looked in one direction.
    x, u = pairs
    return len(np.unique(cells(u[inliers(p, r, k, x, u)], 8)))


def aliases(p, r, views):
    # Search both the room and camera axes. Also transport the winning
    # transform between every ordered pair of scan cameras (including twins).
    for axis in np.vstack((np.eye(3), r.T)):
        for step in range(12, 53, 2):
            for sign in (-1, 1):
                yield p + axis * (sign * step * 0.01), r
    for axis in [np.array([0.0, 1.0, 0.0]), r[:, 2]]:
        for n in (1, 2, 3):
            yield p, R.from_rotvec(axis * (np.pi * n / 2)).as_matrix() @ r
    for _, _, a, u in views:
        for _, _, b, v in views:
            if a is not b:
                yield b + (v @ u.T) @ (p - a), v @ u.T @ r


def distance(a, b):
    return np.linalg.norm(a[0] - b[0]), np.arccos(
        np.clip((np.sum(a[1] * b[1]) - 1) * 0.5, -1, 1)
    )


def distinct(a, b):
    shift, turn = distance(a, b)
    return shift >= 0.10 or turn >= np.radians(5)


def uncertainty(p, r, k, pairs):
    # Linearized single-fit uncertainty in camera coordinates. Count
    # only one correspondence per 8x8, with at most 4 samples per 4x3 cell.
    x, u = pairs
    m = inliers(p, r, k, x, u)
    _, idx = np.unique(cells(u[m], 8), return_index=True)
    u = u[m][idx]
    xyz = ((x[m][idx] - p) @ r) * FLIP
    if len(u) < 6:
        return None
    _, jac = cv2.projectPoints(xyz, np.zeros(3), np.zeros(3), k, None)
    jac = jac[:, :6]
    if np.linalg.cond(jac) > 1e6:
        return None
    err = xyz @ k.T
    rms = np.sqrt(np.mean(np.sum((err[:, :2] / err[:, 2:] - u) ** 2, axis=1)))
    share = max(1, len(u) / (4 * len(np.unique(cells(u, [120, 90])))))
    variances = np.diag(np.linalg.inv(jac.T @ jac))
    spread = (
        3
        * max(0.5, rms)
        * np.sqrt(share * np.array([variances[3:].sum(), variances[:3].sum()]))
    )
    return spread, u


def witness(image, views, camera, sigma):
    """No proposal, flight pose, live depth, motion or track is an input."""
    candidates = []
    pools = []
    for mirror in (False, True):
        k = camera.copy()
        if mirror:
            k[0, 2] = 479 - k[0, 2]
        u, d = features(np.ascontiguousarray(image[:, ::-1] if mirror else image), 500)
        inside = (u[:, 0] < EDGE - 8) | (u[:, 0] >= 480 - EDGE + 8)
        pairs = []
        for j, view in enumerate(views):
            clean, many = matches(view, u[inside], d[inside])
            pairs.append(many)
            for p, r in hypotheses(*clean, k):
                candidates.append((p, r, mirror, j, clean))
        pools.append((k, tuple(map(np.concatenate, zip(*pairs)))))
    if not candidates:
        return
    scored = [support(p, r, *pools[m]) for p, r, m, _, _ in candidates]
    best = max(scored)
    p, r, mirror, _, _ = candidates[np.argmax(scored)]
    if mirror or best < 12:
        return
    leader = (p, r)
    fits = {}
    rival = 0
    for n, (a, b, m, j, pairs) in zip(scored, candidates):
        delta, turn = distance(leader, (a, b))
        if m or distinct(leader, (a, b)):
            rival = max(rival, n)
        elif delta < 0.08 and turn < np.radians(4) and j not in fits:
            result = uncertainty(a, b, camera, pairs)
            if result is not None:
                spread, uv = result
                fits[j] = (spread + [delta, turn], uv)
    if len(fits) < 2:
        return
    uv = np.concatenate([data[1] for data in fits.values()])
    if (
        len(np.unique(cells(uv, [120, 90]))) < 4
        or min((uv[:, 0] < 240).sum(), (uv[:, 0] >= 240).sum()) < 4
    ):
        return
    for a, b in aliases(p, r, views):
        if distinct(leader, (a, b)):
            rival = max(rival, support(a, b, *pools[0]))
    spread = np.max([data[0] for data in fits.values()], axis=0)
    # Add the phone position bound and three scan-scale sigmas over the baseline.
    spread[0] += 0.02 + 3 * sigma * max(np.linalg.norm(p - views[j][2]) for j in fits)
    return [*p, *R.from_matrix(r).as_quat(), *spread, best, rival, len(fits)]


def measure(keys, images, lenses, sigma=0.02):
    scan = lens(lenses[1], 640, 480)
    views = [reference(key_part(key, True), scan) for key in keys]
    views = [v for v in views if len(v[0]) >= 6]
    camera = lens(lenses[0], 480, 270)
    out = np.full((len(images), 12), np.nan)
    if len(views) >= 2:
        for i, img in enumerate(partition(images, True)):
            cv2.setRNGSeed(401)
            w = witness(img, views, camera, sigma)
            if w is not None:
                out[i] = w
    return out
