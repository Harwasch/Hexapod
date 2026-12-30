"""Read-only camera adjustment. Older visits are already in place coordinates.

The last visit is the one being placed. All transforms on it are left deltas
on the supplied poses. Only the checker sees today's full-data live decision.
"""

from __future__ import annotations

import io
import math
import struct
import time
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from scipy.sparse import coo_matrix, csr_matrix  # type: ignore[import-untyped]
from scipy.sparse.linalg import spsolve  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from app.services import joint_check, relocalize
from app.services.joint_check import Evidence, Matches, Surface, Verdict
from app.services.relocalize import AGREE_M, Array, View, apply, matrix

FLIP = np.diag([1.0, -1.0, -1.0, 1.0])


@dataclass(frozen=True)
class Photo:
    pose: list[float]
    patch: bytes  # sensor orientation T2KF
    measured: bool  # False for inferred depth, even if the grid is populated
    motion: bool  # trusted local tracking in this uninterrupted visit


@dataclass(frozen=True)
class Result:
    placement: Array | None  # exactly the supplied live decision on refusal
    verdict: Verdict
    seed: str = ""
    candidate: Array | None = None
    trial_cameras: tuple[tuple[int, Array], ...] = ()  # flat input index and adjusted pose
    evidence: Evidence | None = None
    blocks: int = 0

    @property
    def cameras(self) -> tuple[tuple[int, Array], ...]:
        return self.trial_cameras if self.verdict.propose else ()


@dataclass
class _Features:
    uv: Array
    z: Array
    xyz: Array
    desc: Array
    thumbnail: Array
    surface: Surface | None


def _budget(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise TimeoutError


def _features(photo: Photo, pose: Array, reference: bool, held: bool) -> tuple[_Features, Array]:
    tag, w, h, *k = struct.unpack_from("<4sHH4f", photo.patch)
    if not (
        tag == b"T2KF"
        and 0 < w <= 160
        and 0 < h <= 120
        and all(0.1 <= v <= 10 for v in k[:2])
        and all(0 <= v <= 1 for v in k[2:])
    ):
        raise ValueError("bad header")
    depth = np.frombuffer(photo.patch, "<u2", w * h, 24).reshape(h, w).astype(np.float32) / 1000
    with Image.open(io.BytesIO(photo.patch[24 + 2 * w * h :]), formats=["JPEG"]) as image:
        if max(image.size) > relocalize.MAX_EDGE:
            raise ValueError("oversize")
        gray = image.convert("L")
        gray.thumbnail((1024, 1024))
        pixels = np.asarray(gray)
    size = np.array(gray.size)
    lens = np.array(k) * np.tile(size, 2) * (1920 / max(gray.size))
    keys, desc = cv2.SIFT.create(nfeatures=900, contrastThreshold=0.018).detectAndCompute(
        pixels, None
    )
    uv = (np.array([p.pt for p in keys]).reshape(-1, 2) + 0.5) / size
    xyz = np.full((len(uv), 3), np.nan)
    z = np.zeros(len(uv))
    if len(uv) and photo.measured:
        xy = uv * [w, h] - 0.5
        x, y = np.floor(xy).astype(int).T
        corners = np.array(
            [depth[(y + j) % h, (x + i) % w] for i, j in ((0, 0), (1, 0), (0, 1), (1, 1))]
        )
        sampled = cv2.remap(
            depth, xy.astype(np.float32).reshape(-1, 1, 2), None, cv2.INTER_LINEAR
        ).ravel()
        good = (
            (x >= 0)
            & (x < w - 1)
            & (y >= 0)
            & (y < h - 1)
            & (sampled >= 0.15)
            & (sampled <= 10)
            & (np.ptp(corners, axis=0) < 0.05 * sampled)
        )
        z[good] = sampled[good]
        rays = np.column_stack(((uv - k[2:]) / k[:2], np.ones(len(uv))))
        xyz[good] = apply(pose, rays[good] * z[good, None])
    keep = np.arange(len(uv))
    if reference:
        # Exclude whole landmark neighbourhoods across ALL reference visits.
        # A 4 cm dead band between the two sets protects cell boundaries.
        keep = np.flatnonzero(z > 0)
        cells = xyz[keep] / 0.5
        inside = np.abs(cells - np.rint(cells)).min(1) > 0.04
        test = np.floor(cells).sum(1).astype(int) % 2 == 0
        keep = keep[(test == held) & inside]
    small = cv2.resize(pixels, (16, 12), interpolation=cv2.INTER_AREA).astype(float).ravel()
    descriptors = desc[keep].astype(np.uint8) if len(keep) else np.empty((0, 128), np.uint8)
    return _Features(
        uv[keep] * size * (1920 / max(gray.size)),
        z[keep],
        xyz[keep],
        descriptors,
        (small - small.mean()) / max(1.0, small.std()),
        Surface.read(pixels, depth if photo.measured else None) if held else None,
    ), lens


def _live(view: _Features, photo: Photo) -> View:
    ok = view.z > 0
    return View(
        photo.pose, photo.patch, view.xyz[ok], view.desc[ok].astype(np.float32), view.xyz[ok]
    )


def _pairs(
    features: list[_Features], refs: list[int], queries: list[int], deadline: float
) -> Matches:
    # Retrieve in both directions so a long reference walk cannot starve a short revisit.
    pairs: set[tuple[int, int]] = set()
    small = np.array([f.thumbnail for f in features])
    for left, right in ((refs, queries), (queries, refs)):
        for i in left:
            delta = np.linalg.norm(small[right] - small[i], axis=1)
            for j in np.argsort(delta, kind="stable")[:4]:
                pairs.add(tuple(sorted((i, right[j]))))
    rows: list[tuple[int, int, int, int]] = []
    matcher = cv2.BFMatcher()
    for a, b in sorted(pairs):
        _budget(deadline)
        x, y = features[a].desc, features[b].desc
        if min(len(x), len(y)) < 2:
            continue
        # Keep mutual distinctive correspondences; no geometric gate on test data.
        reverse = {
            m.queryIdx: m.trainIdx
            for m, n in matcher.knnMatch(y, x, k=2)
            if m.distance < 0.75 * n.distance
        }
        rows.extend(
            (a, b, m.queryIdx, m.trainIdx)
            for m, n in matcher.knnMatch(x, y, k=2)
            if m.distance < 0.75 * n.distance and reverse.get(m.trainIdx) == m.queryIdx
        )
    indices = np.array(rows, dtype=int).reshape(-1, 4)
    camera = indices[:, :2]
    index = np.cumsum([0] + [len(f.z) for f in features])[camera] + indices[:, 2:]
    return Matches(
        camera,
        np.concatenate([f.uv for f in features])[index],
        np.concatenate([f.z for f in features])[index],
        np.concatenate([f.xyz for f in features])[index],
    )


def _unique(matches: Matches, spacing: float) -> Matches:
    # One physical location gets one vote even if it was seen in many photographs.
    seen: set[tuple[int, ...]] = set()
    used: set[tuple[float, ...]] = set()
    keep = []
    for i, cell in enumerate(np.floor(matches.xyz[:, 0] / spacing).astype(int)):
        key = tuple(cell.tolist())
        query = (float(matches.camera[i, 1]), *matches.uv[i, 1].tolist())
        if key not in seen and query not in used:
            seen.add(key)
            used.add(query)
            keep.append(i)
    return matches.take(np.array(keep, dtype=int))


def _planar(before: Array, after: Array) -> Array:
    """Fit one translation and yaw to camera centres and three one-metre axes."""
    a, b = before[:, :3, 3], after[:, :3, 3]
    cross = np.einsum("nij,nkj->ik", after[:, :3, :3], before[:, :3, :3])
    cross += (b - b.mean(0)).T @ (a - a.mean(0))
    angle = math.atan2(cross[0, 2] - cross[2, 0], cross[0, 0] + cross[2, 2])
    transform = np.eye(4)
    transform[:3, :3] = Rotation.from_euler("y", angle).as_matrix()
    transform[:3, 3] = np.median(b - a @ transform[:3, :3].T, axis=0)
    return transform


def _resect(matches: Matches, poses: Array, lens: Array) -> list[Array]:
    trials = []
    for i in np.unique(matches.camera[:, 1]):
        m = matches.take(matches.camera[:, 1] == i)
        if len(m.camera) < 6:
            continue
        f, g, x, y = lens[i]
        k = np.array([[f, 0, x], [0, g, y], [0, 0, 1.0]])
        cv2.setRNGSeed(0)
        ok, r, t, inliers = cv2.solvePnPRansac(
            np.ascontiguousarray(m.xyz[:, 0]),
            np.ascontiguousarray(m.uv[:, 1]),
            k,
            None,
            iterationsCount=256,
            reprojectionError=6.0,
            flags=cv2.SOLVEPNP_EPNP,
        )
        if ok and len(inliers) >= 6:
            camera = np.eye(4)
            camera[:3, :3] = cv2.Rodrigues(r)[0].T
            camera[:3, 3] = -camera[:3, :3] @ t.ravel()
            trials.append((len(inliers), _planar(poses[[i]], camera[None])))
    return [p for _, p in sorted(trials, key=lambda v: -v[0])]


def _blocks(camera: Array, visits: Array) -> list[Array]:
    """Each factor has one owner. A camera shared between owners has one unknown."""
    groups: list[set[int]] = []
    rows: list[list[int]] = []
    refs: set[int] = set()
    for i in np.argsort(camera[:, 0], kind="stable"):
        a, b = camera[i].tolist()
        if (
            not groups
            or visits[a] != visits[camera[rows[-1][0], 0]]
            or len(groups[-1] | {a, b}) > 80
            or (a not in refs and len(refs) == 40)
        ):
            groups.append(set())
            refs = set()
            rows.append([])
        refs.add(a)
        rows[-1].append(i)
        groups[-1].update((a, b))
    if not groups:
        raise ValueError("disconnected blocks")
    reached = groups[0].copy()
    while True:
        before = len(reached)
        for group in groups:
            if reached & group:
                reached.update(group)
        if len(reached) == before:
            break
    if any(not group <= reached for group in groups):
        raise ValueError("disconnected blocks")
    return [np.asarray(row) for row in rows]


def _schur(
    train: Matches,
    index: Array,
    initial: Array,
    lens: Array,
    reference: Array,
    links: Array,
    blocks: list[Array],
    deadline: float,
) -> Array:
    """Robust Gauss-Newton. Keep only the shared camera system between blocks."""
    points = train.xyz[:, 0].copy()
    size = 6 * len(initial)
    cols = np.arange(size).reshape(-1, 6)
    current = initial.copy()
    step = np.diff(initial[:, :3, 3], axis=0)[links]

    def evaluate(cameras: Array, world: Array, linearise: bool) -> tuple[float, Array, Array]:
        cost = 0.0
        normal = csr_matrix((size, size))
        rhs = np.zeros(size)
        back = []

        def add(columns: Array, h: Array, g: Array) -> None:
            nonlocal normal
            row = np.broadcast_to(columns[:, :, None], h.shape)
            col = np.broadcast_to(columns[:, None, :], h.shape)
            normal += coo_matrix(
                (h.ravel(), (row.ravel(), col.ravel())), shape=(size, size)
            ).tocsr()
            np.add.at(rhs, columns, g)

        for part in blocks:
            _budget(deadline)
            ids = index[part]
            k = lens[train.camera[part]]
            rotation = cameras[ids, :3, :3].swapaxes(-1, -2)
            vector = world[part, None] - cameras[ids, :3, 3]
            local = (rotation @ vector[..., None])[..., 0]
            z = np.maximum(local[:, :, 2], 0.05)
            slope = k[:, :, :2] / (2 * z[:, :, None])
            observed = train.depth[part]
            depth_weight = (observed > 0) / 0.015
            pixel = slope * local[:, :, :2] + (k[:, :, 2:] - train.uv[part]) / 2
            error = np.dstack((pixel, depth_weight * (z - observed)))
            scale = np.sqrt(1 + error**2)
            cost += float((scale - 1).sum())
            if not linearise:
                continue
            derivative = np.zeros((*z.shape, 3, 3))
            derivative[:, :, 0, 0] = slope[:, :, 0]
            derivative[:, :, 1, 1] = slope[:, :, 1]
            derivative[:, :, :2, 2] = -slope * local[:, :, :2] / z[:, :, None]
            derivative[:, :, 2, 2] = depth_weight
            point = (derivative @ rotation) / np.sqrt(scale[..., None])
            cam = np.concatenate(
                (-point, point @ joint_check.skew(vector.reshape(-1, 3)).reshape(point.shape)),
                axis=3,
            )
            error /= np.sqrt(scale)
            at = cam.swapaxes(-1, -2)
            bt = point.swapaxes(-1, -2)
            cross = (at @ point).reshape(-1, 12, 3)
            inverse = np.linalg.inv((bt @ point).sum(1))
            gradient = (bt @ error[..., None]).sum(1)
            reduced = cross @ inverse
            h = -reduced @ cross.swapaxes(-1, -2)
            diag = at @ cam
            h[:, :6, :6] += diag[:, 0]
            h[:, 6:, 6:] += diag[:, 1]
            g = (at @ error[..., None]).reshape(-1, 12, 1) - reduced @ gradient
            columns = cols[ids].reshape(-1, 12)
            add(columns, h, g[..., 0])
            back.append((part, columns, reduced, inverse @ gradient))

        delta = cameras[:, :3, :3] @ initial[:, :3, :3].transpose(0, 2, 1)
        change = np.column_stack(
            (cameras[:, :3, 3] - initial[:, :3, 3], Rotation.from_matrix(delta).as_rotvec())
        )
        rotated = (delta[links] @ step[..., None])[..., 0]
        relative = change[links + 1] - change[links]
        relative[:, :3] += step - rotated
        motion = np.tile(np.column_stack((-np.eye(6), np.eye(6))), (len(links), 1, 1))
        motion[:, :3, 3:6] = joint_check.skew(rotated)
        for residual, jac, columns, sigma in (
            (
                change[reference],
                np.broadcast_to(np.eye(6), (len(reference), 6, 6)),
                cols[reference],
                np.array([0.03] * 3 + [0.01] * 3),
            ),
            (
                relative,
                motion,
                np.column_stack((cols[links], cols[links + 1])),
                np.array([0.015] * 3 + [0.005] * 3),
            ),
        ):
            scale = np.sqrt(1 + (residual / sigma) ** 2)
            cost += float((scale - 1).sum())
            if linearise:
                jt = jac.swapaxes(-1, -2) / (scale * sigma**2)[:, None]
                add(columns, jt @ jac, (jt @ residual[..., None])[..., 0])
        if not linearise:
            return cost, cameras, world
        dc = spsolve(normal, -rhs)
        dp = np.empty_like(points)
        for part, columns, reduced, bias in back:
            dp[part] = -(bias + reduced.swapaxes(-1, -2) @ dc[columns, None])[..., 0]
        if not np.isfinite(dc).all() or not np.isfinite(dp).all():
            raise ValueError("singular blocks")
        return cost, dc.reshape(-1, 6), dp

    for _ in range(100):
        cost, dc, dp = evaluate(current, points, True)
        for fraction in (1.0, 0.5, 0.25, 0.125, 0.0625):
            trial = current.copy()
            trial[:, :3, 3] += fraction * dc[:, :3]
            trial[:, :3, :3] = (
                Rotation.from_rotvec(fraction * dc[:, 3:]).as_matrix() @ current[:, :3, :3]
            )
            trial_points = points + fraction * dp
            value = evaluate(trial, trial_points, False)[0]
            if value <= cost:
                current, points = trial, trial_points
                break
        if value > cost:
            break
        if cost - value <= 1e-5 * max(1.0, cost):
            return current
    raise ValueError("blocks did not converge")


def _bundle(
    train: Matches,
    poses: Array,
    lens: Array,
    motion: Array,
    visits: Array,
    seed: Array,
    deadline: float,
) -> tuple[Array, tuple[tuple[int, Array], ...]]:
    """Joint bundle adjustment of both ends of every track with one metric map."""
    ids, index = np.unique(train.camera, return_inverse=True)
    index = index.reshape(-1, 2)
    count, n = len(ids), len(index)
    query = visits[ids] == visits[-1]
    initial = poses[ids].copy()
    initial[query] = seed @ initial[query]
    # Local motion constrains changes in relative pose, never a cross-session jump.
    i = np.flatnonzero((np.diff(visits[ids]) == 0) & motion[ids[:-1]] & motion[ids[1:]])
    step = np.diff(initial[:, :3, 3], axis=0)[i]
    reference = np.flatnonzero(~query)
    if len(poses) > 80:
        adjusted = _schur(
            train, index, initial, lens, reference, i, _blocks(train.camera, visits), deadline
        )
        placement = _planar(poses[ids[query]], adjusted[query])
        return placement, tuple((int(j), p @ FLIP) for j, p in zip(ids, adjusted, strict=True))
    f = lens[train.camera, :2]
    centre = lens[train.camera, 2:]
    offset = 6 * count
    x0 = np.r_[np.zeros(offset), train.xyz[:, 0].ravel()]

    def cameras(x: Array) -> tuple[Array, Array, Array]:
        changes = x[:offset].reshape(-1, 6)
        delta = Rotation.from_rotvec(changes[:, 3:]).as_matrix()
        result = initial.copy()
        result[:, :3, :3] = delta @ initial[:, :3, :3]
        result[:, :3, 3] += changes[:, :3]
        return result, changes, delta

    def residual(x: Array) -> Array:
        _budget(deadline)
        current, change, rotation = cameras(x)
        world = x[offset:].reshape(-1, 1, 3)
        local = np.einsum("nsi,nsij->nsj", world - current[index, :3, 3], current[index, :3, :3])
        z = local[:, :, 2]
        pixel = f * local[:, :, :2] / np.maximum(z[:, :, None], 0.05) + centre
        depth = np.where(train.depth > 0, (z - train.depth) / 0.015, 0)
        reprojection = np.dstack(((pixel - train.uv) / 2, depth))
        # The existing place defines the gauge softly. All its cameras can move.
        prior = change[reference] / ([0.03] * 3 + [0.01] * 3)
        relative = change[i + 1] - change[i]
        relative[:, :3] += step - np.einsum("nij,nj->ni", rotation[i], step)
        relative /= [0.015] * 3 + [0.005] * 3
        return np.concatenate((reprojection.ravel(), prior.ravel(), relative.ravel()))

    # Each observation touches only one camera and one landmark. Finite differences
    # on disjoint columns can be evaluated together, even for a long walk.
    columns = np.arange(offset).reshape(-1, 6)
    xyz = np.broadcast_to(np.arange(offset, len(x0)).reshape(-1, 1, 3), (n, 2, 3))
    blocks = [
        np.concatenate((columns[index], xyz), axis=2).reshape(-1, 9).repeat(3, 0),
        columns[reference].repeat(6, 0),
        np.column_stack((columns[i], columns[i + 1])).repeat(6, 0),
    ]
    row = np.concatenate(
        [
            np.arange(len(b)).repeat(b.shape[1]) + sum(map(len, blocks[:j]))
            for j, b in enumerate(blocks)
        ]
    )
    col = np.concatenate([b.ravel() for b in blocks])
    pattern = csr_matrix((np.ones_like(col), (row, col)), shape=(sum(map(len, blocks)), len(x0)))
    result = least_squares(
        residual,
        x0,
        jac_sparsity=pattern,
        tr_solver="lsmr",
        x_scale="jac",
        loss="soft_l1",
        max_nfev=30,
        ftol=1e-5,
    )
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError("bundle did not converge")
    adjusted = cameras(result.x)[0]
    placement = _planar(poses[ids[query]], adjusted[query])
    return placement, tuple((int(j), p @ FLIP) for j, p in zip(ids, adjusted, strict=True))


def _fit(train: Matches) -> relocalize.Fit | None:
    valid = train.depth[:, 1] > 0
    return relocalize.fit_points(train.xyz[valid, 1], train.xyz[valid, 0])


def _start(
    train: Matches,
    views: list[View],
    poses: Array,
    lens: Array,
    queries: list[int],
    references: list[list[int]],
    deadline: float,
) -> tuple[Array, str, list[Array]]:
    def sample(indices: list[int]) -> list[View]:
        ids = np.linspace(0, len(indices) - 1, min(len(indices), 8)).round().astype(int)
        return [views[indices[i]] for i in ids if len(views[indices[i]].xyz)]

    fits = []
    mine = sample(queries)
    for group in references:
        _budget(deadline)
        others = sample(group)
        if mine and others:
            fit = relocalize.solve(mine, others)
            if fit:
                fits.append(fit)
            if not fit or not fit.automatic:
                fit = relocalize.agree(mine, others, deadline)
                _budget(deadline)  # agree can stop between pairs
                if fit:
                    fits.append(fit)
    fits.sort(key=lambda fit: (fit.automatic, fit.candidate, fit.stats["inliers"]), reverse=True)
    modes = [fit.transform for fit in fits]
    if fits:
        source = "automatic" if fits[0].automatic else "candidate"
    else:
        modes = _resect(train, poses, lens)
        source = "resection"
    if not modes:
        raise ValueError("no seed")
    # Peel independent modes from the remaining training correspondences. An
    # ambiguous match must also compete with the alternative that lost RANSAC.
    remaining = train
    for _ in range(4):
        _budget(deadline)
        rival = _fit(remaining)
        if rival is None:
            break
        modes.append(rival.transform)
        d, _ = joint_check.errors(remaining, poses, lens, rival.transform)
        remaining = remaining.take(d > AGREE_M)
    return modes[0], source, modes


def _distinct(modes: list[Array], candidate: Array, centre: Array) -> list[Array]:
    # The same separation as the live second-mode veto, evaluated at the scan.
    distinct = [candidate]
    for pose in modes:
        for other in distinct:
            shift = np.linalg.norm(apply(pose, centre) - apply(other, centre))
            turn = Rotation.from_matrix(pose[:3, :3] @ other[:3, :3].T).magnitude()
            if shift < 2 * AGREE_M and turn < math.radians(2 * relocalize.AGREE_DEG):
                break
        else:
            distinct.append(pose)
    return distinct[1:]


def solve(
    scans: list[list[Photo]],
    live: Array | None,
    *,
    outdoors: bool = False,
    deadline: float = math.inf,
    memory_mb: int = 512,
) -> Result:
    """Return a proposal or the unchanged live transform (None for a live refusal).

    The deadline is monotonic. Admission budgets compressed input, OpenCV scratch
    and per-frame arrays before decoding. Never return the best prefix on a stop.
    """
    try:
        _budget(deadline)
        if len(scans) < 2 or any(len(scan) < 3 for scan in scans):
            raise ValueError("insufficient views")
        photos = [p for scan in scans for p in scan]
        required = 96_000_000 + sum(len(p.patch) + 650_000 for p in photos)
        if required > memory_mb * 1_000_000:
            raise MemoryError
        visits = np.repeat(np.arange(len(scans)), [len(scan) for scan in scans])
        motion = np.array([p.motion for p in photos])
        poses = np.array([matrix(p.pose) @ FLIP for p in photos])
        if not np.isfinite(poses).all():
            raise ValueError("invalid pose")
        # Contiguous two-frame bursts, excluded from seeding, matching and adjustment.
        local = np.concatenate([np.arange(len(scan)) for scan in scans])
        test = np.isin(local % 6, [1, 2])
        new = visits == visits[-1]
        features, intrinsics = [], []
        for j, p in enumerate(photos):
            _budget(deadline)
            feature, k = _features(p, poses[j], not new[j], bool(test[j]))
            features.append(feature)
            intrinsics.append(k)
        lens = np.array(intrinsics)
        refs = [np.flatnonzero((visits == s) & ~test).tolist() for s in range(len(scans) - 1)]
        queries = np.flatnonzero(new & ~test).tolist()
        train = _pairs(features, np.flatnonzero(~new & ~test).tolist(), queries, deadline)
        if len(train.camera) < 12:
            raise ValueError("insufficient training matches")
        views = [_live(f, p) for f, p in zip(features, photos, strict=True)]
        seed, source, modes = _start(train, views, poses, lens, queries, refs, deadline)
        distance, px = joint_check.errors(train, poses, lens, seed)
        # A moved surface cannot pull the bundle from a different pose mode.
        stable = train.take((distance <= AGREE_M) & (px <= 96))
        if len(photos) > 80:
            # Sample each visit independently. A first walk through the same room
            # must not take every landmark and disconnect all subsequent visits.
            by_visit = visits[stable.camera[:, 0]]
            parts = [_unique(stable.take(by_visit == j), 0.06) for j in range(len(scans) - 1)]
            if any(len(part.camera) < 12 for part in parts):
                raise ValueError("disconnected blocks")
            stable = Matches(
                *(
                    np.concatenate([getattr(part, key) for part in parts])
                    for key in ("camera", "uv", "depth", "xyz")
                )
            )
        else:
            stable = _unique(stable, 0.06)
        if len(stable.camera) < 12:
            raise ValueError("insufficient stable matches")
        centres = joint_check.regions(stable.xyz[:, 0])
        area = joint_check.assign(stable.xyz[:, 0], centres)
        blocks = len(_blocks(stable.camera, visits)) if len(photos) > 80 else 1
        candidate, cameras = _bundle(stable, poses, lens, motion, visits, seed, deadline)

        def leave_out(i: int) -> Array | None:
            other = stable.take(area != i)
            fit = _fit(other)
            if not fit:
                return None
            try:
                return _bundle(other, poses, lens, motion, visits, fit.transform, deadline)[0]
            except ValueError:
                return None  # no independent check for this area

        held = _pairs(
            features,
            np.flatnonzero(~new & test).tolist(),
            np.flatnonzero(new & test).tolist(),
            deadline,
        )
        held = _unique(held, 0.1)
        rivals = _distinct(modes, candidate, poses[queries, :3, 3].mean(0)[None])
        reference: dict[int, Surface] = {}
        query: dict[int, Surface] = {}
        for j, feature in enumerate(features):
            if feature.surface is not None:
                (query if new[j] else reference)[j] = feature.surface
        evidence = Evidence(
            held,
            poses,
            lens,
            visits * len(photos) + local // 6,
            centres,
            rivals,
            candidate,
            tuple(leave_out(i) for i in range(3)),
            reference,
            query,
        )
        verdict = joint_check.check(
            evidence, candidate, live if live is not None else np.eye(4), outdoors=outdoors
        )
        _budget(deadline)
        return Result(
            candidate if verdict.propose else live,
            verdict,
            source,
            candidate,
            cameras,
            evidence,
            blocks,
        )
    except (MemoryError, TimeoutError) as error:
        reason = "memory" if isinstance(error, MemoryError) else "deadline"
    except (ValueError, cv2.error, struct.error, OSError, np.linalg.LinAlgError) as error:
        reason = str(error) if isinstance(error, ValueError) else "invalid observations"
    return Result(live, Verdict(reason=reason))


@dataclass(frozen=True)
class Review:
    """Only a new link after a live refusal can affect the graph."""

    stats: dict[str, object]
    fit: relocalize.Fit | None = None
    reference: int = 0


def review(scans: list[list[Photo]], live: Array | None, deadline: float) -> Review:
    result = solve(scans, live, deadline=deadline)
    v, data = result.verdict, result.evidence
    stats: dict[str, object] = {
        "method": "joint",
        "reason": v.reason,
        "samePlace": v.same_place,
        "sharedBias": v.shared_bias,
        "support": v.support,
        "tracks": v.tracks,
        "areas": [
            {
                "centre": a.centre,
                "tracks": a.count,
                "estimateMm": a.estimate_mm if math.isfinite(a.estimate_mm) else None,
                "disagreement": a.disagreement,
                "coherent": a.coherent,
                "status": a.status,
            }
            for a in v.areas
        ],
    }
    if data is None or result.candidate is None:
        return Review(stats)
    if live is not None:
        # Check the actual live pose separately. A bent true revisit also
        # contradicted it, so this evidence is for the audit alone.
        if all(photo.measured for scan in scans for photo in scan):
            overlap = joint_check.surfaces(data, live)
            stats["liveSurfaces"] = [[s.agreeing, s.compared] for s in overlap]
            if any(s.veto == "contradicting region" for s in overlap):
                stats["reason"] = "contradicting region"
        return Review(stats)
    if not v.propose:
        return Review(stats)
    # Attach the single new edge to the visit with most independent held support.
    # The other references stay fixed, and all must survive the write-side checks.
    held = data.held
    d, px = joint_check.errors(held, data.poses, data.lens, result.candidate)
    hits = (d <= AGREE_M) & (px <= 96)
    owner = np.repeat(np.arange(len(scans)), [len(s) for s in scans])
    reference = int(np.bincount(owner[held.camera[hits, 0]]).argmax())
    points = held.xyz[hits, 0]
    spread = np.linalg.svd(points - points.mean(0), compute_uv=False)[1] / math.sqrt(len(points))
    fit = relocalize.Fit(
        result.candidate,
        {
            "inliers": v.support,
            "fraction": v.support / v.tracks,
            "rmsM": float(np.sqrt(np.mean(d[hits] ** 2))),
            "spreadM": float(spread),
        },
    )
    stats.update(fit.stats)
    return Review(stats, fit, reference)
