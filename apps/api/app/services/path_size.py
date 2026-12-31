"""Lining up a scan whose recorded path is the wrong size.

A phone measures depth in true metres, but the path it walks can come out short: LR1 on
2026-12-30 was 12% short, 42% in its first half and 11% in its second. Every photo pair then
names a slightly different position for the scan, and `relocalize.agree` finds too few that
share one. All pairs still name the same direction, and their positions slide along the
path. So solve for one turn, one offset and a size for each part of either path.

Only the scan's own points are moved for that. What comes out is still one rigid move, whose
error (`offM`) is what the wrong size leaves over: the scan's shape is not repaired here.

With this much freedom a room that looks alike fits too, so a fit counts only when the
pictures confirm it (`place_check.confirms`).
"""

from collections.abc import Sequence
from dataclasses import replace

import numpy as np

from app.services.relocalize import (
    AGREE_DEG,
    AGREE_M,
    Array,
    Fit,
    PhotoPair,
    View,
    apply,
    matrix,
    pose_of,
    rigid,
)

#: Sizes are solved for this many equal lengths of each path.
PARTS = 4
#: How short each half of one path is tried to be, to find the pairs that belong together.
RATES = np.arange(-0.1, 0.5, 0.1)
SEEDS = 40
SEED_M = 0.15
#: A match belongs to the fit within this distance, as in `relocalize.agree`.
MATCH_M = 0.06


def _parts(centres: Array) -> Array:
    """(PARTS, photos, 3): how far each photo moves when that part of the path grows by 1."""
    steps = np.diff(centres, axis=0)
    walked = np.r_[0, np.cumsum(np.linalg.norm(steps, axis=1))]
    middle = (walked[:-1] + walked[1:]) / 2 / max(walked[-1], 1e-6)
    part = np.minimum((middle * PARTS).astype(int), PARTS - 1)
    out = np.zeros((PARTS, *centres.shape))
    for k in range(PARTS):
        out[k, 1:] = np.cumsum(steps * (part == k)[:, None], axis=0)
    return np.asarray(out - out.mean(1, keepdims=True))


class _Pairs:
    """The solved pairs, each by the middle of its matches in both scans."""

    def __init__(self, found: Sequence[PhotoPair], shares: list[Array]) -> None:
        self.found = found
        self.shares = shares
        self.j = np.array([f[0] for f in found])
        self.i = np.array([f[1] for f in found])
        self.turn = np.array([f[2].transform[:3, :3] for f in found])
        self.yaw = np.arctan2(self.turn[:, 0, 2], self.turn[:, 2, 2])
        self.weight = np.array([f[2].stats["inliers"] for f in found])
        good = [
            np.linalg.norm(apply(fit.transform, a) - b, axis=1) < MATCH_M
            for _, _, fit, a, b in found
        ]
        self.a = np.array([f[3][g].mean(0) for f, g in zip(found, good, strict=True)])
        self.b = np.array([f[4][g].mean(0) for f, g in zip(found, good, strict=True)])
        # One path at a time, each half by its own size.
        half = PARTS // 2
        halves = [np.array([x[:half].sum(0), x[half:].sum(0)]) for x in shares]
        sizes = [(p, q) for p in RATES for q in RATES]
        self.mine = np.array([np.tensordot(z, halves[0], 1)[self.j] for z in sizes])
        self.theirs = -np.array([np.tensordot(z, halves[1], 1)[self.i] for z in sizes])

    def alike(self, yaw: float, reach: float = 1.0) -> Array:
        turn = np.abs((self.yaw - yaw + np.pi) % (2 * np.pi) - np.pi)
        return np.asarray(np.degrees(turn) < reach * AGREE_DEG)

    def group(self, among: Array) -> tuple[float, Array, int]:
        """The heaviest set of pairs that name one place at some size of either path."""
        top: tuple[float, Array, int] = (0.0, np.zeros(len(among), bool), 0)
        seeds = np.nonzero(among)[0]
        for k in seeds[np.argsort(-self.weight[seeds], kind="stable")][:SEEDS]:
            some = np.nonzero(self.alike(self.yaw[k]) & among)[0]
            turn = self.turn[k].T
            gap = (self.a[some] @ turn - self.b[some])[None] + np.concatenate(
                (self.mine[:, some] @ turn, self.theirs[:, some])
            )
            seed = int(np.nonzero(some == k)[0][0])
            near = ((gap - gap[:, seed : seed + 1]) ** 2).sum(2) < SEED_M**2
            votes = near @ self.weight[some]
            best = int(np.argmax(votes))
            if votes[best] > top[0]:
                chosen = np.zeros(len(among), bool)
                chosen[some[near[best]]] = True
                top = (float(votes[best]), chosen, int(k))
        return top

    def sizes(self, group: Array, turn: Array) -> tuple[Array, Array]:
        """Least squares for each part's size and the offset, under one turn."""
        n = np.nonzero(group)[0]
        w = np.sqrt(np.minimum(self.weight[n], 100) / 100)[:, None]
        columns = [(x[self.j[n]] @ turn.T * w).ravel() for x in self.shares[0]]
        columns += [(-x[self.i[n]] * w).ravel() for x in self.shares[1]]
        rows = np.column_stack((*columns, np.kron(w, np.eye(3))))
        # A part few photos saw takes the size of the others, and all lean towards true.
        even = np.eye(PARTS) - 1 / PARTS
        lean = np.zeros((4 * PARTS, 2 * PARTS + 3))
        lean[: 2 * PARTS, : 2 * PARTS] = 0.3 * np.kron(np.eye(2), even)
        lean[2 * PARTS :, : 2 * PARTS] = 0.09 * np.eye(2 * PARTS)
        gap = ((self.b[n] - self.a[n] @ turn.T) * w).ravel()
        x = np.linalg.lstsq(np.r_[rows, lean], np.r_[gap, np.zeros(4 * PARTS)], rcond=None)[0]
        return x[: 2 * PARTS], x[2 * PARTS :]


def fit(
    live: list[View], baseline: list[View], found: Sequence[PhotoPair]
) -> tuple[Fit, list[View], list[View]] | None:
    """The move that lays `live` on `baseline`, and both scans' views where their photos
    really were, for the picture check: `live` straightened maps on by the same move."""
    from scipy.spatial import cKDTree  # type: ignore[import-untyped]

    if len(found) < 8:
        return None
    pairs = _Pairs(found, [_parts(np.array([v.pose[:3] for v in x])) for x in (live, baseline)])
    _, group, seed = pairs.group(np.ones(len(found), bool))
    if group.sum() < 4:
        return None
    turn = pairs.turn[seed]
    for _ in range(6):
        size, offset = pairs.sizes(group, turn)
        mine = np.tensordot(size[:PARTS], pairs.shares[0], 1)
        theirs = np.tensordot(size[PARTS:], pairs.shares[1], 1)
        gap = (pairs.a + mine[pairs.j]) @ turn.T + offset - pairs.b - theirs[pairs.i]
        yaw = float(np.arctan2(turn[0, 2], turn[2, 2]))
        before, group = group, (np.linalg.norm(gap, axis=1) < AGREE_M) & pairs.alike(yaw)
        n = np.nonzero(group)[0]
        if len(n) < 4:
            return None
        a = np.concatenate([found[k][3] + mine[found[k][0]] for k in n])
        b = np.concatenate([found[k][4] + theirs[found[k][1]] for k in n])
        straight = np.eye(4)
        straight[:3, :3], straight[:3, 3] = turn, offset
        for radius in (0.1, MATCH_M):
            keep = np.linalg.norm(apply(straight, a) - b, axis=1) < radius
            if keep.sum() < 12:
                return None
            straight = rigid(a[keep], b[keep])
        turn = straight[:3, :3]
        if (group == before).all():
            break
    error = np.linalg.norm(apply(straight, a) - b, axis=1)
    keep = error < MATCH_M
    # The scan as it is stored, wrong size and all, can only be laid down in one piece.
    a = np.concatenate([found[k][3] for k in n])[keep]
    b = np.concatenate([found[k][4] for k in n])[keep]
    transform = rigid(a, b)
    off = np.linalg.norm(apply(transform, a) - b, axis=1)
    # The best position clearly elsewhere, as in `agree`, with the same freedom.
    away = ~((np.linalg.norm(gap, axis=1) < 2 * AGREE_M) & pairs.alike(yaw, 2))
    rival = pairs.group(away)[0]
    back = np.linalg.inv(transform) @ straight
    ours = []
    for view, move in zip(live, mine, strict=True):
        pose = matrix(view.pose)
        pose[:3, 3] += move
        ours.append(replace(view, pose=pose_of(back @ pose), surface=view.surface + move))
    refs = [
        replace(v, pose=[*(np.array(v.pose[:3]) + move).tolist(), *v.pose[3:]])
        for v, move in zip(baseline, theirs, strict=True)
    ]
    js, is_ = sorted(set(pairs.j[n].tolist())), sorted(set(pairs.i[n].tolist()))
    tree = cKDTree(np.concatenate([baseline[i].surface + theirs[i] for i in is_]))
    distance, _ = tree.query(
        apply(straight, np.concatenate([ours[j].surface[::5] for j in js])),
        distance_upper_bound=0.1,
    )

    def walked(views: list[View], used: list[int]) -> float:
        return float(np.linalg.norm(np.ptp([views[k].pose[:3] for k in used], axis=0)))

    return (
        Fit(
            transform,
            dict(
                inliers=int(keep.sum()),
                fraction=float(pairs.weight[group].sum() / pairs.weight.sum()),
                rmsM=float(np.sqrt(np.mean(error[keep] ** 2))),
                offM=float(np.sqrt(np.mean(off**2))),
                spreadM=float(np.linalg.svd(a - a.mean(0), compute_uv=False)[1] / np.sqrt(len(a))),
                pairs=len(n),
                mine=len(js),
                theirs=len(is_),
                rival=float(rival / pairs.weight[group].sum()),
                surface=float(np.isfinite(distance).mean()),
                walkedM=min(walked(live, js), walked(baseline, is_)),
                sizeLow=float(1 + size.min()),
                sizeHigh=float(1 + size.max()),
            ),
        ),
        ours,
        refs,
    )
