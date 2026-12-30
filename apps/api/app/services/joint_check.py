"""Independent checks on the rigid transforms the viewer can actually display."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from scipy.stats import binom, t  # type: ignore[import-untyped]

from app.services.relocalize import AGREE_M, Array, apply

NO_DETAIL = "not accurate enough to share detail"


@dataclass(frozen=True)
class Matches:
    """One measured reference and one revisit observation per row, in input frames."""

    camera: Array  # [pair, side] index into camera-to-world poses (OpenCV axes)
    uv: Array  # image coordinates scaled to a 1920 px long edge
    depth: Array  # axial metres, zero if unavailable
    xyz: Array  # lifted independently in each visit, NaN for missing range

    def take(self, index: Array) -> Matches:
        return Matches(self.camera[index], self.uv[index], self.depth[index], self.xyz[index])


@dataclass(frozen=True)
class Area:
    centre: tuple[float, ...]
    count: int
    displacement_m: float
    estimate_m: float
    pixels: float
    leave_out_m: float
    status: str
    disagreement: float
    coherent: bool
    agreeing: int
    compared: int

    @property
    def estimate_mm(self) -> float:
        return 1000 * self.estimate_m


@dataclass(frozen=True)
class Verdict:
    same_place: bool = False
    propose: bool = False
    reason: str = ""
    tracks: int = 0
    support: int = 0
    rival_support: tuple[int, ...] = ()
    margin: float = -math.inf
    improvement_m: float = 0
    uncertainty_m: float = math.inf
    areas: tuple[Area, ...] = ()
    shared_bias: str = "unknown"


def regions(points: Array) -> Array:
    """Three deterministic spatial partitions learned from training support alone."""
    centres = [points[np.argmin(np.linalg.norm(points - np.mean(points, axis=0), axis=1))]]
    for _ in range(2):
        distances = np.linalg.norm(points[:, None] - np.array(centres), axis=2)
        centres.append(points[distances.min(1).argmax()])
    result = np.array(centres)
    for _ in range(6):
        label = assign(points, result)
        for i in range(len(result)):
            if np.any(label == i):
                result[i] = points[label == i].mean(0)
    return result


def assign(points: Array, centres: Array) -> Array:
    return np.argmin(np.linalg.norm(points[:, None] - centres, axis=2), axis=1)


def errors(matches: Matches, poses: Array, lens: Array, transform: Array) -> tuple[Array, Array]:
    """Raw metric error and worse of the two reprojections. Never fit to these errors."""
    a, b = matches.xyz.transpose(1, 0, 2)
    moved = apply(transform, b)
    distance = np.linalg.norm(a - moved, axis=1)
    pixels = np.zeros(len(a))
    for side, target in enumerate((moved, apply(np.linalg.inv(transform), a))):
        ids = matches.camera[:, side]
        local = np.einsum("ni,nij->nj", target - poses[ids, :3, 3], poses[ids, :3, :3])
        f, c = lens[ids, :2], lens[ids, 2:]
        delta = (matches.uv[:, side] - c) / f
        offset = local[:, :2] - local[:, 2:] * delta
        front = local[:, 2] > 0
        residual = np.linalg.norm(f * offset, axis=1) / np.maximum(1e-6, local[:, 2])
        # Without query range the only measurable error is lateral miss at reference depth.
        if side == 1:
            distance = np.where(np.isnan(distance), np.linalg.norm(offset, axis=1), distance)
        else:
            residual[np.isnan(b[:, 0])] = 0
            front |= np.isnan(b[:, 0])
        pixels = np.maximum(pixels, np.where(front, residual, np.inf))
    return distance, pixels


@dataclass(frozen=True)
class Surface:
    gray: Array  # long edge 320
    depth: Array | None  # smooth axial samples only, in metres

    @classmethod
    def read(cls, pixels: Array, depth: Array | None) -> Surface:
        scale = 320 / max(pixels.shape)
        gray = cv2.resize(pixels, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if depth is not None:
            kernel = np.ones((3, 3), np.uint8)
            span = cv2.dilate(depth, kernel) - cv2.erode(depth, kernel)
            depth = np.where((depth > 0.15) & (depth < 10) & (span < 0.05 * depth), depth, 0)
        return cls(gray, depth)


@dataclass(frozen=True)
class Overlap:
    agreeing: int
    compared: int
    # Independently sampled axial discrepancies, including textureless surfaces.
    axial: Array  # query burst, landmark cell, signed error

    @property
    def veto(self) -> str:
        if self.compared < 3:
            return "missing surface context"
        return "contradicting region" if 2 * self.agreeing <= self.compared else ""


@dataclass(frozen=True)
class Evidence:
    """Frozen after training. Rechecks change only the displayed placement."""

    held: Matches
    poses: Array
    lens: Array
    bursts: Array  # per camera
    centres: Array
    rivals: list[Array]
    fitted: Array
    omitted: tuple[Array | None, ...]
    reference: dict[int, Surface]
    query: dict[int, Surface]


def _cells(points: Array) -> Array:
    return np.floor(points * 2).astype(int)


def _correlations(a: Array, b: Array, uv: Array, xy: Array) -> Array:
    # One patch per cell per view. A small local search tolerates sampling and
    # interpolation error. Mean and contrast normalisation remove affine lighting.
    scores = np.full(len(uv), np.nan)
    for i, (u, v) in enumerate(zip(uv, xy, strict=True)):
        template = cv2.getRectSubPix(a, (11, 11), tuple(u))
        patch = cv2.getRectSubPix(b, (15, 15), tuple(v))
        if cv2.meanStdDev(template)[1][0, 0] >= 8 and cv2.meanStdDev(patch)[1][0, 0] >= 8:
            scores[i] = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max()
    return scores


def surfaces(data: Evidence, placement: Array) -> list[Overlap]:
    """Look for counterexamples where features need not have matched at all."""
    refs = np.array(list(data.reference), dtype=int)
    votes: dict[tuple[int, ...], list[float]] = {}
    axial: list[list[tuple[int, int, float]]] = [[] for _ in data.centres]
    indices: dict[tuple[int, ...], int] = {}
    for q, query in data.query.items():
        if not len(refs):
            break
        pose = placement @ data.poses[q]
        distance = np.linalg.norm(data.poses[refs, :3, 3] - pose[:3, 3], axis=1)
        forward = np.linalg.norm(data.poses[refs, :3, 2] - pose[:3, 2], axis=1)
        r = int(refs[np.argmin(distance + 3 * forward)])
        ref = data.reference[r]
        if ref.depth is None:
            continue
        y, x = np.nonzero(ref.depth)
        uv = (np.column_stack((x, y)) + 0.5) * ref.gray.shape[::-1] / ref.depth.shape[::-1]
        rays = (6 * uv - data.lens[r, 2:]) / data.lens[r, :2]
        points = apply(
            data.poses[r], np.column_stack((rays, np.ones(len(y)))) * ref.depth[y, x, None]
        )
        local = apply(np.linalg.inv(pose), points)
        xy = (
            local[:, :2] / np.maximum(0.05, local[:, 2:]) * data.lens[q, :2] + data.lens[q, 2:]
        ) / 6
        valid = (local[:, 2] > 0.15) & (_cells(points).sum(1) % 2 == 0)
        valid &= np.abs(points * 2 - np.rint(points * 2)).min(1) > 0.04
        for image, coords in ((ref.gray, uv), (query.gray, xy)):
            valid &= np.all((coords >= 8) & (coords < np.array(image.shape[::-1]) - 8), axis=1)
        if query.depth is not None:
            grid = np.floor(xy * query.depth.shape[::-1] / query.gray.shape[::-1]).astype(int)
            z = query.depth[grid[:, 1] % query.depth.shape[0], grid[:, 0] % query.depth.shape[1]]
            delta = z - local[:, 2]
            valid &= (z > 0) & (np.abs(delta) <= AGREE_M)
        selected = np.flatnonzero(valid)
        keys, first, groups = np.unique(
            _cells(points[selected]), axis=0, return_index=True, return_inverse=True
        )
        pick = selected[first]
        labels = assign(points[pick], data.centres)
        scores = _correlations(ref.gray, query.gray, uv[pick] - 0.5, xy[pick] - 0.5)
        for j, cell in enumerate(keys):
            key = (int(labels[j]), *cell.tolist())
            if np.isfinite(scores[j]):
                votes.setdefault(key, []).append(float(scores[j]))
            if query.depth is not None:
                value = np.median(delta[selected[groups.ravel() == j]])
                axial[key[0]].append(
                    (data.bursts[q], indices.setdefault(key, len(indices)), float(value))
                )
    result = []
    for i, rows in enumerate(axial):
        agreed = [np.median(values) > 0.5 for key, values in votes.items() if key[0] == i]
        result.append(Overlap(int(sum(agreed)), len(agreed), np.array(rows).reshape(-1, 3)))
    return result


def margin(wins: int, losses: int, trials: int) -> float:
    """Log evidence above the Bonferroni threshold under the fair cell null."""
    return float(-binom.logsf(wins - 1, wins + losses, 0.5) - math.log(100 * trials))


def _vote(points: Array, scores: Array) -> Array:
    cells, index = np.unique(_cells(points), axis=0, return_inverse=True)
    return np.bincount(index.ravel(), weights=scores, minlength=len(cells))


def _p95(values: Array) -> float:
    return float(np.quantile(values, 0.95, method="inverted_cdf"))


def skew(points: Array) -> Array:
    x, y, z = points.T
    zero = np.zeros(len(points))
    return np.stack((zero, -z, y, z, zero, -x, -y, x, zero), axis=1).reshape(-1, 3, 3)


def _weights(groups: Array) -> Array:
    rng = np.random.default_rng(0)
    weights = np.ones((256, len(groups)))
    for column in groups.T:
        ids, index = np.unique(column, return_inverse=True)
        weights *= rng.exponential(size=(256, len(ids)))[:, index]
    return weights


def _precision(data: Evidence, tracks: Matches, placement: Array) -> Array:
    # Pixel and axial noise act along different directions in world space.
    # Propagate the bundle's two observation scales through backprojection.
    covariance = np.zeros((len(tracks.camera), 3, 3))
    for side in range(2):
        ids = tracks.camera[:, side]
        k = data.lens[ids]
        rays = np.column_stack(((tracks.uv[:, side] - k[:, 2:]) / k[:, :2], np.ones(len(ids))))
        rotations = data.poses[ids, :3, :3]
        if side:
            rotations = placement[:3, :3] @ rotations
        axes = rotations.copy()
        axes[:, :, :2] *= (2 * tracks.depth[:, side, None] / k[:, :2])[:, None, :]
        axes[:, :, 2] = 0.015 * (rotations @ rays[:, :, None])[:, :, 0]
        covariance += axes @ axes.transpose(0, 2, 1)
    return np.linalg.inv(np.linalg.cholesky(covariance))


def _design(held: Matches, centre: Array) -> Array:
    # Acquisition order is observable even when no frame timestamps were retained.
    # A time trend estimates displacement at each observed end of a bent path.
    ids = held.camera[:, 1]
    time = (ids - ids.mean()) / max(1, np.ptp(ids))
    translation = np.broadcast_to(np.eye(3), (len(ids), 3, 3))
    return np.concatenate(
        (translation, -skew(held.xyz[:, 0] - centre), translation * time[:, None, None]), axis=2
    )


def _field(jac: Array, delta: Array, weights: Array) -> Array:
    # Fit the observed discrepancy, never apply it to a point or pose.
    normal = jac.transpose(0, 2, 1)
    n = jac.shape[2]
    h = (weights @ (normal @ jac).reshape(-1, n * n)).reshape(-1, n, n)
    rhs = (weights @ (normal @ delta[:, :, None]).reshape(-1, n)).reshape(-1, n, 1)
    return np.linalg.solve(h, rhs)[:, :, 0]


def _projected(data: Evidence, tracks: Matches, placement: Array, field: Array) -> float:
    pixels = np.zeros(len(field))
    for side in range(2):
        ids = tracks.camera[:, side]
        poses = data.poses[ids] if side == 0 else placement @ data.poses[ids]
        p = tracks.xyz[:, 0] - poses[:, :3, 3]
        both = np.stack((p, p + field), axis=1) @ poses[:, :3, :3]
        if np.any(both[:, :, 2] <= 0):
            return math.inf
        uv = both[:, :, :2] / both[:, :, 2:]
        pixels = np.maximum(
            pixels, np.linalg.norm((uv[:, 1] - uv[:, 0]) * data.lens[ids, :2], axis=1)
        )
    return _p95(pixels)


def _axial_bound(axial: Array) -> float:
    if len(axial) < 3:
        return math.inf
    weights = _weights(axial[:, :2])
    # Signed within a cell, then absolute across surfaces with differing normals.
    values = axial[:, 2]
    medians = np.empty(len(values))
    for cell in np.unique(axial[:, 1]):
        mask = axial[:, 1] == cell
        medians[mask] = abs(np.median(values[mask]))
    return _p95(weights @ medians / weights.sum(1))


def _area(
    data: Evidence,
    i: int,
    selected: Array,
    distance: Array,
    pixels: Array,
    placement: Array,
    overlap: Overlap,
    limit: float,
    same: bool,
) -> Area:
    held = data.held.take(selected)
    measured = np.isfinite(held.xyz[:, 1, 0])
    tracks = held.take(measured)
    points = tracks.xyz[:, 0]
    bad = (distance[selected] > AGREE_M) | (pixels[selected] > 96)
    error = bound = leave = px = math.inf
    coherent = False
    if len(points) >= 10:
        design = _design(held, data.centres[i])
        jac = design[measured]
        precision = _precision(data, tracks, placement)
        weighted = precision @ jac
        delta = apply(placement, tracks.xyz[:, 1]) - points
        # Start at the component median so even extreme mismatches have bounded influence.
        observed = (precision @ delta[:, :, None])[:, :, 0]
        residual = delta - np.median(delta, axis=0)
        try:
            for _ in range(5):
                scale = max(0.015, 1.4826 * float(np.median(abs(residual))))
                length = np.linalg.norm(residual, axis=1)
                weight = np.square(np.maximum(0, 1 - (length / (4.685 * scale)) ** 2))
                beta = _field(weighted, observed, weight)[0]
                field = jac @ beta
                residual = delta - field
            outliers = np.linalg.norm(residual, axis=1) > 3 * scale
            bad[measured] = outliers
            if outliers.sum() >= 3:
                tree = cKDTree(residual[outliers])
                coherent = bool(
                    np.any(tree.query_ball_point(residual[outliers], 0.03, return_length=True) >= 3)
                )
            _, cells = np.unique(_cells(points), axis=0, return_inverse=True)
            groups = np.column_stack((data.bursts[tracks.camera], cells.ravel()))
            error = float(np.linalg.norm(design @ beta, axis=1).max())
            px = _projected(data, held, placement, design @ beta)
            omitted = data.omitted[i]
            if omitted is not None:
                change = placement @ np.linalg.inv(data.fitted) @ omitted
                held_out = apply(change, tracks.xyz[:, 1]) - points
                leave_beta = _field(weighted, (precision @ held_out[:, :, None])[:, :, 0], weight)[
                    0
                ]
                leave = float(np.linalg.norm(design @ leave_beta, axis=1).max())
            keep = ~outliers
            if keep.sum() >= 10 and all(len(np.unique(col)) >= 3 for col in groups[keep].T):
                samples = _field(weighted, observed, _weights(groups) * weight)
                far = np.linalg.norm(np.einsum("nij,bj->bni", design, samples), axis=2).max(1)
                bursts = groups[:, 1]
                offsets = [
                    np.linalg.norm(np.median(delta[keep & (bursts == j)], axis=0))
                    for j in np.unique(bursts[keep])
                ]
                bound = max(error, _p95(far), max(offsets), leave, _axial_bound(overlap.axial))
        except np.linalg.LinAlgError:
            pass  # degenerate landmark geometry has no finite bound
    share = float(bad.mean()) if len(bad) else 1.0
    ok = same and not coherent and share < 0.5 and bound <= limit and px <= 2
    return Area(
        tuple(data.centres[i].tolist()),
        len(bad),
        error,
        bound,
        px,
        leave,
        "relative pass" if ok else NO_DETAIL,
        share,
        coherent,
        overlap.agreeing,
        overlap.compared,
    )


def _uncertainty(gains: Array, groups: Array) -> float:
    """Paired delete-group jackknife. A burst or a whole region is one deletion."""
    values = np.unique(groups)
    n = len(values)
    if n < 3:
        return math.inf
    means = [gains[groups != i].mean() for i in values]
    return float(t.ppf(0.95, n - 1) * np.std(means) * math.sqrt(n - 1))


def paired_gain(data: Evidence, old: Array, distance: Array) -> tuple[float, float]:
    label = assign(data.held.xyz[:, 0], data.centres)
    gains = np.minimum(old, 2 * AGREE_M) - np.minimum(distance, 2 * AGREE_M)
    gain = float(gains.mean()) if len(gains) else 0.0
    uncertainty = max(
        _uncertainty(gains, label), _uncertainty(gains, data.bursts[data.held.camera[:, 1]])
    )
    return gain, uncertainty


def check(data: Evidence, candidate: Array, today: Array, *, outdoors: bool = False) -> Verdict:
    """Recheck a rigid placement. No features, matches or cameras are fitted here."""
    held, centres = data.held, data.centres
    distance, pixels = errors(held, data.poses, data.lens, candidate)
    points = held.xyz[:, 0]
    label = assign(points, centres)
    hits = (distance <= AGREE_M) & (pixels <= 96)
    support = int(hits.sum())
    trials = 1 + len(data.rivals)
    votes = _vote(points, 2 * hits - 1)
    wins = int((votes > 0).sum())
    gap = margin(wins, len(votes) - wins, trials)
    competing = []
    ambiguous = False
    for rival in data.rivals:
        d, p = errors(held, data.poses, data.lens, rival)
        other = (d <= AGREE_M) & (p <= 96)
        competing.append(int(other.sum()))
        exclusive = hits.astype(int) - other
        votes = _vote(points, exclusive)
        gap = min(gap, margin(int((votes > 0).sum()), int((votes < 0).sum()), trials))
        for i in range(3):
            subset = label == i
            if not np.any(_vote(points[subset], exclusive[subset]) > 0):
                ambiguous = True

    a, b, c = centres
    lengths = np.linalg.norm(np.array([a - b, b - c, c - a]), axis=1)
    height = np.linalg.norm(np.cross(a - b, a - c)) / max(1e-9, lengths.max())
    overlap = surfaces(data, candidate)
    reason = next((s.veto for s in overlap if s.veto), "")
    if support < 40:
        reason = "fewer than 40 held tracks"
    elif (
        lengths.min() < 1 or height < 0.5 or any((hits & (label == i)).sum() < 10 for i in range(3))
    ):
        reason = "insufficient separated regions"
    elif gap <= 0 or ambiguous:
        reason = "rival or no overlap"
    same = not reason
    areas = tuple(
        _area(data, i, label == i, distance, pixels, candidate, s, 0.05 if outdoors else 0.02, same)
        for i, s in enumerate(overlap)
    )
    old, _ = errors(held, data.poses, data.lens, today)
    gain, uncertainty = paired_gain(data, old, distance)
    if same and not gain > uncertainty:
        reason = "no clear gain over today"
    return Verdict(
        same,
        not reason,
        reason,
        len(hits),
        support,
        tuple(competing),
        gap,
        gain,
        uncertainty,
        areas,
    )
