"""Counterexamples to an automatic fit, sampled independently of feature matches."""

import struct
import time
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from app.services.relocalize import AGREE_M, Array, View, apply, matrix

BUDGET_S = 2.0
MEMORY_BYTES = 32 << 20
# Stream a pair at a time. View.read has already limited the JPEG to 2048 on its
# longest edge and depth to 160 x 120. Reserve space for decoding and projection.
WORK_BYTES = 16 << 20
FLIP = np.diag([1, -1, -1, 1])


def _budget(deadline: float, cells: int) -> None:
    if time.monotonic() >= deadline:
        raise TimeoutError
    # Include Python vote lists, tuples and the three distance columns per cell.
    if WORK_BYTES + cells * 1024 > MEMORY_BYTES:
        raise MemoryError


def _image(view: View) -> tuple[Array, Array, Array]:
    w, h, *lens = struct.unpack_from("<HH4f", view.patch, 4)
    z = np.frombuffer(view.patch, "<u2", w * h, 24).reshape(h, w).astype(np.float32) * 0.001
    kernel = np.ones((3, 3), np.uint8)
    span = cv2.dilate(z, kernel) - cv2.erode(z, kernel)
    depth = np.where((z > 0.15) & (z < 10) & (span < 0.05 * z), z, 0)
    jpeg = np.frombuffer(view.patch, np.uint8, offset=24 + 2 * w * h)
    image = cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
    if image is None:
        raise ValueError("Invalid image")
    scale = 320 / max(image.shape)
    gray = cv2.resize(image, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return gray, depth, np.array(lens) * np.tile(gray.shape[::-1], 2)


def _regions(points: Array) -> Array:
    # Three spatial partitions of the common cells. Spread the initial centres
    # before Lloyd iterations so a busy corner doesn't take all three.
    centres = [points[np.linalg.norm(points - points.mean(0), axis=1).argmin()]]
    for _ in range(2):
        distance = np.linalg.norm(points[:, None] - centres, axis=2)
        centres.append(points[distance.min(1).argmax()])
    for _ in range(6):
        labels = np.linalg.norm(points[:, None] - centres, axis=2).argmin(1)
        for i in range(3):
            if np.any(labels == i):
                centres[i] = points[labels == i].mean(0)
    return np.asarray(labels)


@dataclass
class _Pair:
    a: Array
    b: Array
    uv: Array
    xy: Array
    z: Array
    focal: Array
    cells: Array
    valid: Array
    deadline: float
    previous: int = 0

    def peaks(self, xy: Array, radius: Array, parity: int) -> Iterator[tuple[int, float, Array]]:
        valid = self.valid & (self.cells.sum(1) % 2 == parity)
        for image, coords, margin in ((self.a, self.uv, 6), (self.b, xy, 6 + radius[:, None])):
            valid &= np.all(
                (coords >= margin) & (coords < np.array(image.shape[::-1]) - margin), axis=1
            )
        keep = np.flatnonzero(valid)
        _, first = np.unique(self.cells[keep], axis=0, return_index=True)
        _budget(self.deadline, self.previous + len(first))
        for n in keep[first]:
            _budget(self.deadline, 0)
            template = cv2.getRectSubPix(self.a, (11, 11), tuple(self.uv[n] - 0.5))
            width = 11 + 2 * int(radius[n])
            patch = cv2.getRectSubPix(self.b, (width, width), tuple(xy[n] - 0.5))
            if cv2.meanStdDev(template)[1][0, 0] < 8 or cv2.meanStdDev(patch)[1][0, 0] < 8:
                continue
            scores = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, pos = cv2.minMaxLoc(scores)
            yield int(n), score, np.asarray(pos) - radius[n]

    def prediction(self) -> Array:
        # Only odd cells estimate the one transverse translation for this pair.
        scale = self.focal / np.maximum(0.15, self.z[:, None])
        radius = 2 + np.ceil(scale.max(1) * AGREE_M).astype(int)
        offsets = []
        for n, score, shift in self.peaks(self.xy, radius, 1):
            if score > 0.5:
                offsets.append((n, shift))
        if len(offsets) < 3:
            return self.xy
        indices, pixels = zip(*offsets, strict=True)
        observed = scale[list(indices)]
        delta = np.median(np.asarray(pixels) / observed, axis=0)
        delta *= AGREE_M / max(AGREE_M, float(np.linalg.norm(delta)))
        if np.count_nonzero(np.max(abs(delta * observed - pixels), axis=1) <= 2) < 3:
            return self.xy
        return self.xy + delta * scale

    def scores(self, shifted: bool) -> Iterator[tuple[int, float]]:
        # Even cells only vote, within two pixels of the common prediction.
        xy = self.prediction() if shifted else self.xy
        for n, score, _ in self.peaks(xy, np.full(len(self.z), 2), 0):
            yield n, score


def check(mine: list[View], refs: list[View], fit: Array, deadline: float) -> list[list[int]]:
    """A displacement may explain a contradiction, never introduce one."""
    if not _review(mine, refs, fit, deadline, shifted=False):
        return []
    return _review(mine, refs, fit, deadline, shifted=True)


def confirms(mine: Sequence[View], refs: Sequence[View], fit: Array, deadline: float) -> bool:
    """Whether every region shows the same picture. Unlike `check`, silence is a no.

    Simulated: at least 77% of each region agrees at a true position, at most 52% in a room
    with the same layout, floor, rug and pictures.
    """
    for shifted in (False, True):
        counts = _regional(mine, refs, fit, deadline, shifted=shifted)
        if counts and all(n >= 3 and 3 * yes >= 2 * n for yes, n in counts):
            return True
    return False


def _review(
    mine: list[View], refs: list[View], fit: Array, deadline: float, *, shifted: bool
) -> list[list[int]]:
    """Return regional [agreement, compared] counts only for positive contradictions."""
    counts = _regional(mine, refs, fit, deadline, shifted=shifted)
    if counts and min(n for _, n in counts) >= 3 and any(2 * yes <= n for yes, n in counts):
        return counts
    return []


def _regional(
    mine: Sequence[View], refs: Sequence[View], fit: Array, deadline: float, *, shifted: bool
) -> list[list[int]]:
    if not mine or not refs:
        return []
    _budget(deadline, 0)
    poses = np.array([matrix(v.pose) @ FLIP for v in refs])
    votes: dict[tuple[int, ...], list[float]] = defaultdict(list)
    for j in np.linspace(0, len(mine) - 1, min(8, len(mine))).round().astype(int):
        _budget(deadline, len(votes))
        pose = fit @ matrix(mine[j].pose) @ FLIP
        distance = np.linalg.norm(poses[:, :3, 3] - pose[:3, 3], axis=1)
        forward = np.linalg.norm(poses[:, :3, 2] - pose[:3, 2], axis=1)
        i = int(np.argmin(distance + 3 * forward))
        a, depth, k = _image(refs[i])
        b, query, lens = _image(mine[j])
        y, x = np.nonzero(depth)
        uv = (np.column_stack((x, y)) + 0.5) * a.shape[::-1] / depth.shape[::-1]
        rays = (uv - k[2:]) / k[:2]
        points = apply(poses[i], np.column_stack((rays, np.ones(len(x)))) * depth[y, x, None])
        local = apply(np.linalg.inv(pose), points)
        z = local[:, 2]
        xy = local[:, :2] / np.maximum(0.05, z[:, None]) * lens[:2] + lens[2:]
        grid = np.floor(xy * query.shape[::-1] / b.shape[::-1]).astype(int)
        seen = query[grid[:, 1] % query.shape[0], grid[:, 0] % query.shape[1]]
        cells = np.floor(points * 2).astype(int)
        valid = (z > 0.15) & (seen > 0) & (abs(seen - z) <= AGREE_M)
        valid &= abs(points * 2 - np.rint(points * 2)).min(1) > 0.04
        pair = _Pair(a, b, uv, xy, z, lens[:2], cells, valid, deadline, len(votes))
        for n, score in pair.scores(shifted):
            key = tuple(cells[n].tolist())
            _budget(deadline, len(votes) + 1)
            votes[key].append(score)
    counts = _counts(votes)
    _budget(deadline, len(votes))
    return counts


def _counts(votes: dict[tuple[int, ...], list[float]]) -> list[list[int]]:
    if len(votes) < 9:
        return []
    labels = _regions(np.array(list(votes)))
    same = np.array([np.median(v) > 0.5 for v in votes.values()])
    return [[int(sum(same[labels == i])), int(sum(labels == i))] for i in range(3)]
