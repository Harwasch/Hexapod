"""Metric RGB-D registration. This module also runs standalone in the live simulator."""

import io
import struct
import time
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image

Array = np.ndarray[Any, Any]
#: The longest keyframe edge any reader accepts (keyframes.MAX_EDGE).
MAX_EDGE = 2048
cv2.setNumThreads(1)


# scipy is imported where it is used: ~0.16 s of every API and worker start otherwise.


def matrix(pose: list[float]) -> Array:
    from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

    transform = np.eye(4)
    transform[:3, :3] = Rotation.from_quat(pose[3:]).as_matrix()
    transform[:3, 3] = pose[:3]
    return transform


def pose_of(transform: Array) -> list[float]:
    from scipy.spatial.transform import Rotation

    return [*transform[:3, 3].tolist(), *Rotation.from_matrix(transform[:3, :3]).as_quat().tolist()]


def apply(transform: Array, points: Array) -> Array:
    return np.asarray(points @ transform[:3, :3].T + transform[:3, 3])


@dataclass
class View:
    pose: list[float]
    patch: bytes
    xyz: Array
    descriptors: Array
    surface: Array

    @classmethod
    def read(cls, pose: list[float], patch: bytes, lens: dict[str, Any] | None = None) -> "View":
        """`lens`: the finished build's, in the same pixels, instead of the phone's own."""
        if (
            len(patch) < 24
            or max(map(abs, pose)) > 2000
            or not 0.9 < np.linalg.norm(pose[3:]) < 1.1
        ):
            raise ValueError("Invalid pose or patch")
        tag, w, h, fx, fy, cx, cy = struct.unpack_from("<4sHH4f", patch)
        if (
            tag != b"T2KF"
            or not 0 < w <= 160
            or not 0 < h <= 120
            or not 0.1 <= fx <= 10
            or not 0.1 <= fy <= 10
            or not 0 <= cx <= 1
            or not 0 <= cy <= 1
        ):
            raise ValueError("Invalid intrinsics")
        depth = (
            np.frombuffer(patch, dtype="<u2", count=w * h, offset=24)
            .reshape(h, w)
            .astype(np.float32)
            * 0.001
        )
        jpeg = patch[24 + 2 * w * h :]
        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
            if max(image.size) > MAX_EDGE:
                raise ValueError("Oversized keyframe")
            # Full-resolution keyframes (Quality Fast, up to MAX_EDGE) match at the
            # 1024 px the live ones were tuned at. Intrinsics are normalized.
            gray_image = image.convert("L")
            if max(gray_image.size) > 1024:
                gray_image.thumbnail((1024, 1024))
            gray = np.asarray(gray_image)
        transform = matrix(pose)

        def lift(uv: Array, z: Array) -> Array:
            if lens is None:
                local = np.column_stack(((uv[:, 0] - cx) * z / fx, (cy - uv[:, 1]) * z / fy, -z))
            else:
                x, y = rays(lens, uv).T
                local = np.column_stack((x * z, -y * z, -z))
            return apply(transform, local)

        y, x = np.nonzero((depth >= 0.15) & (depth <= 10))
        if not len(x):
            raise ValueError("Empty depth")
        surface = lift((np.column_stack((x, y)) + 0.5) / [w, h], depth[y, x])
        # Same SIFT, ratio and depth-edge checks as tools/live/register.
        points, desc = cv2.SIFT.create(nfeatures=900, contrastThreshold=0.018).detectAndCompute(
            gray, None
        )
        if not points:
            return cls(pose, patch, np.empty((0, 3)), np.empty((0, 128), np.float32), surface)
        uv = (np.array([p.pt for p in points]) + 0.5) / gray.shape[::-1]
        xy = uv * [w, h] - 0.5
        ij = np.floor(xy).astype(int)
        i, j = ij.T
        valid = (i >= 0) & (j >= 0) & (i < w - 1) & (j < h - 1)
        corners = np.array(
            [depth[(j + b) % h, (i + a) % w] for a, b in ((0, 0), (1, 0), (0, 1), (1, 1))]
        )
        z = cv2.remap(
            depth, xy.astype(np.float32).reshape(-1, 1, 2), None, cv2.INTER_LINEAR
        ).ravel()
        valid &= (z >= 0.15) & (z <= 10) & (np.ptp(corners, axis=0) < 0.05 * z)
        return cls(pose, patch, lift(uv[valid], z[valid]), desc[valid], surface)


def rays(lens: dict[str, Any], uv: Array) -> Array:
    """Where each image point (0 to 1) looks: right and down per metre ahead, undistorted."""
    p = lens["params"]
    k = np.array([[p["fx"], 0, p["cx"]], [0, p["fy"], p["cy"]], [0, 0, 1]], float)
    bend = np.array([p.get(name, 0.0) for name in ("k1", "k2", "p1", "p2")], float)
    pixels = (uv * [lens["width"], lens["height"]]).astype(float).reshape(-1, 1, 2)
    if not len(pixels):
        return np.empty((0, 2))
    return np.asarray(cv2.undistortPoints(pixels, k, bend)).reshape(-1, 2)


def tilt_deg(transform: Array) -> float:
    """Angle the fit turns +Y (gravity up) by. ARKit worlds are both gravity aligned."""
    up = transform[:3, :3] @ np.array([0.0, 1.0, 0.0])
    return float(np.degrees(np.arccos(np.clip(up[1] / np.linalg.norm(up), -1, 1))))


@dataclass
class Fit:
    transform: Array
    stats: dict[str, float]

    def __post_init__(self) -> None:
        self.stats.setdefault("tiltDeg", tilt_deg(self.transform))

    @property
    def candidate(self) -> bool:
        """Enough support to ask the person, never enough to merge on its own."""
        return (
            self.stats["spreadM"] >= 0.5
            and self.stats["tiltDeg"] <= 5
            and (self.stats["fraction"] >= 0.46 or self.stats["inliers"] >= 210)
        )

    @property
    def automatic(self) -> bool:
        if "offM" in self.stats:
            return self._stretched
        if "pairs" in self.stats:
            return self._agreed
        # R13 raised the R12 operating point (210 inliers, fraction 0.46) after a
        # phone revisit auto-joined the wrong frame. Same-room sim revisits score
        # 830-1060 inliers at fraction >= 0.70 and a lookalike room 33-49 at <= 0.21
        # (tools/live sim.places), so the margin on both sides is still wide.
        return (
            self.stats["inliers"] >= 300
            and self.stats["fraction"] >= 0.5
            and self.stats["rmsM"] <= 0.0175
            and self.stats["spreadM"] >= 0.5
            and self.stats["tiltDeg"] <= 2
        )

    @property
    def _agreed(self) -> bool:
        """`agree`: many photo pairs, each solved alone, name one position.

        Its evidence is the agreement, so `fraction` plays no part: that is a share of the
        matches of every pair compared, and in a real room most pairs do not overlap.

        A phone's path bends by a few centimetres over a walk, so more photos agreeing on
        one position are each a little further off, while their middle gets surer. The error
        allowed is that of the middle: 1.75 cm, as for a single strong match, with every
        photo counted once. Never past 4 cm: matches are cut at 6, where chance reads 4.6.
        LR1 on 2026-12-27: 13 photos against 9 at 3.6 cm, within 1 degree and 2 cm of where
        the LiDAR surfaces put it. Photos of three other places found no position at all.
        """
        photos = min(self.stats["mine"], self.stats["theirs"])
        return (
            self.stats["pairs"] >= 8
            and self.stats["mine"] >= 3
            and self.stats["theirs"] >= 3
            and self.stats["rival"] <= 1 / 3
            and self.stats["inliers"] >= 200
            and self.stats["rmsM"] <= min(0.0175 * photos**0.5, 0.04)
            and self.stats["spreadM"] >= 0.5
            and self.stats["tiltDeg"] <= 2
            and self.stats["surface"] >= 0.5
        )

    @property
    def _stretched(self) -> bool:
        """`path_size.fit`: agreement once each part of the path may have its own size.

        Never enough alone: `place_check.confirms` must see the same pictures too. Two rooms
        with one layout, rug and pictures pass here. `offM` is what is left when the scan is
        laid down in one piece; past 25 cm it would only read as a second room.
        """
        return (
            self.stats["pairs"] >= 12
            and self.stats["mine"] >= 5
            and self.stats["theirs"] >= 4
            and self.stats["rival"] <= 1 / 3
            and self.stats["inliers"] >= 300
            and self.stats["rmsM"] <= 0.035
            and self.stats["offM"] <= 0.25
            and self.stats["sizeLow"] >= 0.9
            and self.stats["sizeHigh"] <= 1.5
            and self.stats["walkedM"] >= 1
            and self.stats["spreadM"] >= 0.5
            and self.stats["tiltDeg"] <= 2
            and self.stats["surface"] >= 0.8
        )

    @property
    def confidence(self) -> float:
        """A 0-1 display score for the prompt. A heuristic, not a probability."""
        terms = (
            self.stats["inliers"] / 600,
            self.stats["fraction"] / 0.7,
            (0.03 - self.stats["rmsM"]) / 0.0125,
            self.stats["spreadM"] / 0.5,
            (5 - self.stats["tiltDeg"]) / 5,
        )
        return float(np.prod(np.clip(terms, 0, 1)))


def rigid(a: Array, b: Array) -> Array:
    # Orthogonal Procrustes, disallowing reflections and scale changes.
    u, _, vt = np.linalg.svd((b - b.mean(0)).T @ (a - a.mean(0)))
    r = u @ np.diag([1, 1, np.linalg.det(u @ vt)]) @ vt
    t = np.eye(4)
    t[:3, :3] = r
    t[:3, 3] = b.mean(0) - r @ a.mean(0)
    return t


def level(a: Array, b: Array) -> Array:
    """`rigid`, turning about gravity only: a scan is never moved by more than that."""
    x, y = a - a.mean(0), b - b.mean(0)
    turn = np.arctan2(
        (y[:, 0] * x[:, 2] - y[:, 2] * x[:, 0]).sum(), (y[:, 0] * x[:, 0] + y[:, 2] * x[:, 2]).sum()
    )
    c, s = np.cos(turn), np.sin(turn)
    t = np.eye(4)
    t[:3, :3] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    t[:3, 3] = b.mean(0) - t[:3, :3] @ a.mean(0)
    return t


def _rigid_each(a: Array, b: Array) -> tuple[Array, Array]:
    """`rigid` for many point sets at once (k, n, 3): the turns and the shifts."""
    middle_a, middle_b = a.mean(1), b.mean(1)
    u, _, vt = np.linalg.svd(
        np.einsum("kni,knj->kij", b - middle_b[:, None], a - middle_a[:, None])
    )
    u[:, :, 2] *= np.linalg.det(u @ vt)[:, None]
    turns = u @ vt
    return turns, middle_b - np.einsum("kij,kj->ki", turns, middle_a)


def correspond(frame: View, ref: View, matcher: Any) -> tuple[Array, Array]:
    """The two views' matching features, as points in their own frames."""
    if len(frame.xyz) < 2 or len(ref.xyz) < 2:
        return np.empty((0, 3)), np.empty((0, 3))
    matches = [
        (m.queryIdx, m.trainIdx)
        for m, n in matcher.knnMatch(frame.descriptors, ref.descriptors, k=2)
        if m.distance < 0.75 * n.distance
    ]
    if not matches:
        return np.empty((0, 3)), np.empty((0, 3))
    i, j = np.array(matches).T
    return frame.xyz[i], ref.xyz[j]


def solve(live: list[View], baseline: list[View], seed: list[float] | None = None) -> Fit | None:
    matcher = cv2.BFMatcher()
    pairs = [correspond(frame, ref, matcher) for frame in live for ref in baseline]
    if not pairs:
        return None
    return fit_points(
        np.concatenate([a for a, _ in pairs]), np.concatenate([b for _, b in pairs]), seed
    )


#: Three-point guesses at a fit, a multiple of the batch below.
TRIALS = 256


def fit_points(a: Array, b: Array, seed: list[float] | None = None) -> Fit | None:
    from scipy.spatial import cKDTree  # type: ignore[import-untyped]

    if len(a) < 12:
        return None
    # Generate seeds from paired metre coordinates. Both cameras have depth.
    rng = np.random.default_rng(2718)
    best = np.zeros(len(a), bool)
    if seed is not None:
        best = np.linalg.norm(apply(matrix(seed), a) - b, axis=1) < 0.06
    # Solved in batches: one at a time, these trials were most of a comparison's time.
    draws = np.array([rng.choice(len(a), 3, replace=False) for _ in range(TRIALS)])
    for batch in draws.reshape(-1, 16, 3):
        turns, shifts = _rigid_each(a[batch], b[batch])
        moved = np.einsum("kij,nj->kni", turns, a) + shifts[:, None]
        masks = ((moved - b) ** 2).sum(2) < 0.06**2
        k = int(np.argmax(masks.sum(1)))
        if masks[k].sum() > best.sum():
            best = masks[k]
            if best.mean() > 0.75:
                break
    for radius in (0.06, 0.04, 0.03):
        if best.sum() < 12:
            return None
        trial = rigid(a[best], b[best])
        error = np.linalg.norm(apply(trial, a) - b, axis=1)
        best = error < radius
    if best.sum() < 12:
        return None
    trial = rigid(a[best], b[best])
    # Point-to-point ICP on the feature-supported surfaces. Do not let
    # overlap on a blank wall count as additional visual support.
    supported = a[best]
    tree = cKDTree(b[best])
    for _ in range(3):
        distance, index = tree.query(apply(trial, supported))
        keep = distance < 0.03
        if keep.sum() < 12:
            return None
        trial = rigid(supported[keep], b[best][index[keep]])
    error = np.linalg.norm(apply(trial, a[best]) - b[best], axis=1)
    return Fit(
        trial,
        dict(
            inliers=int(best.sum()),
            fraction=float(best.mean()),
            rmsM=float(np.sqrt(np.mean(error**2))),
            spreadM=float(
                np.linalg.svd(a[best] - a[best].mean(0), compute_uv=False)[1] / np.sqrt(best.sum())
            ),
        ),
    )


#: `agree`: a photo pair counts from this many matches kept after its own solve.
PAIR_INLIERS = 15
#: Two pairs agree when they put the scan's middle this close together, turned this alike.
AGREE_M = 0.1
AGREE_DEG = 3.0


#: Which photos, the pair's own fit, and its matched points in either scan.
PhotoPair = tuple[int, int, Fit, Array, Array]


def agree(
    live: list[View],
    baseline: list[View],
    deadline: float | None = None,
    found: list[PhotoPair] | None = None,
) -> Fit | None:
    """Where the scan sits, by photo pairs that were each solved alone and agree.

    `solve` pools the matches of every pair it is given. When most pairs do not overlap, as
    in a real room, their stray matches drown the few pairs that do. Here every pair names a
    position by itself; stray ones scatter, true ones land together. `found` receives the
    solved pairs, for `path_size`.
    """
    from scipy.spatial import cKDTree

    if not live or not baseline:
        return None
    matcher = cv2.BFMatcher()
    found = [] if found is None else found
    # In a fixed shuffled order, so a deadline leaves an even sample of the pairs.
    for n in np.random.default_rng(1).permutation(len(live) * len(baseline)):
        if deadline is not None and time.monotonic() > deadline:
            break
        j, i = divmod(int(n), len(baseline))
        a, b = correspond(live[j], baseline[i], matcher)
        if len(a) < PAIR_INLIERS:
            continue
        fit = fit_points(a, b)
        if fit and fit.stats["inliers"] >= PAIR_INLIERS and fit.stats["tiltDeg"] < 5:
            found.append((j, i, fit, a, b))
    if len(found) < 2:
        return None
    middle = np.mean([v.pose[:3] for v in live], axis=0)[None]
    spots = np.array([apply(f.transform, middle)[0] for _, _, f, _, _ in found])
    turns = np.array([np.arctan2(f.transform[0, 2], f.transform[2, 2]) for _, _, f, _, _ in found])
    weight = np.array([f.stats["inliers"] for _, _, f, _, _ in found])

    def near(k: int, reach: float = 1.0) -> Array:
        turn = np.degrees(np.abs((turns - turns[k] + np.pi) % (2 * np.pi) - np.pi))
        return np.asarray(
            (np.linalg.norm(spots - spots[k], axis=1) < reach * AGREE_M)
            & (turn < reach * AGREE_DEG)
        )

    votes = np.array([weight[near(k)].sum() for k in range(len(found))])
    k = int(np.argmax(votes))
    group = near(k)
    # The best position clearly elsewhere: a room with two alike corners has a strong one.
    away = ~near(k, 2)
    rival = max((weight[near(int(n)) & away].sum() for n in np.nonzero(away)[0]), default=0)
    a = np.concatenate([found[n][3] for n in np.nonzero(group)[0]])
    b = np.concatenate([found[n][4] for n in np.nonzero(group)[0]])
    transform = found[k][2].transform
    for radius in (0.1, 0.06, 0.06):
        keep = np.linalg.norm(apply(transform, a) - b, axis=1) < radius
        if keep.sum() < 12:
            return None
        transform = rigid(a[keep], b[keep])
    error = np.linalg.norm(apply(transform, a) - b, axis=1)
    keep = error < 0.06
    if keep.sum() < 12:
        return None
    # The LiDAR says it independently: surfaces the agreeing photos saw must land on ones
    # their counterparts saw.
    mine = {found[n][0] for n in np.nonzero(group)[0]}
    theirs = {found[n][1] for n in np.nonzero(group)[0]}
    tree = cKDTree(np.concatenate([baseline[i].surface for i in theirs]))
    distance, _ = tree.query(apply(transform, np.concatenate([live[j].surface[::5] for j in mine])))
    # Judged tilted, placed level. Dropping the tilt afterwards leaves its share of the error
    # in the shift and heading: 1.40 cm against 1.27 on 26,861 spots of the first real pair.
    return Fit(
        level(a[keep], b[keep]),
        dict(
            tiltDeg=tilt_deg(transform),
            inliers=int(keep.sum()),
            fraction=float(weight[group].sum() / weight.sum()),
            rmsM=float(np.sqrt(np.mean(error[keep] ** 2))),
            spreadM=float(
                np.linalg.svd(a[keep] - a[keep].mean(0), compute_uv=False)[1] / np.sqrt(keep.sum())
            ),
            pairs=int(group.sum()),
            mine=len(mine),
            theirs=len(theirs),
            rival=float(rival / votes[k]),
            surface=float((distance < 0.1).mean()),
        ),
    )


def place_fit(live: list[View], baseline: list[View], deadline: float | None = None) -> Fit | None:
    """For a place the person picked: the pooled fit, or many agreeing pairs without it."""
    fit = solve(live, baseline)
    if fit and fit.automatic:
        return fit
    agreed = agree(live, baseline, deadline)
    return agreed if agreed and agreed.automatic else fit
