"""How far two finished scans of one room sit apart, by their surfaces and by their photos.

Surfaces alone can't tell: a wall that slid along itself still lies on itself. So spots
matched between a photo of one scan and a photo of the other are placed on their own scan's
model, each through its own cameras; the two places should be the same. The gap is given as
the app shows it, on the phone's uncorrected paths, and after one rigid move, a move with a
size, and a bend, each fitted to half of the photos and judged on the others.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from scipy.spatial import cKDTree

#: Photos within this of each other, and turned at most this much apart, are compared.
NEAR_M, FACING, PARTNERS = 1.5, 0.7, 3
#: A spot matched wrongly lands anywhere: within one photo pair, this is agreement.
AGREE_M, LEAST = 0.05, 15
#: Surfaces further apart than this are two things, not one that moved.
REACH_M = 0.3
CELL_M = 1.0


@dataclass
class Photo:
    grey: Any
    k: Any
    #: Camera to scan, OpenCV axes (x right, y down, z ahead).
    pose: Any
    #: The same on the phone's own path.
    phone: Any
    time: float


def stats(d: Any) -> dict[str, float]:
    d = np.abs(np.asarray(d, float))
    if not len(d):
        return {"n": 0}
    q = np.percentile(d, [50, 95])
    return {
        "n": len(d),
        "median_cm": round(100 * q[0], 2),
        "p95_cm": round(100 * q[1], 2),
        "over2cm": round(float(np.mean(d > 0.02)), 3),
        "over5cm": round(float(np.mean(d > 0.05)), 3),
    }


def fit(a: Any, b: Any, sized: bool = False) -> Any:
    """Least squares 4x4 taking a onto b."""
    ca, cb = a.mean(0), b.mean(0)
    u, s, vt = np.linalg.svd((b - cb).T @ (a - ca))
    flip = np.diag([1, 1, np.sign(np.linalg.det(u @ vt))])
    out = np.eye(4)
    turn = u @ flip @ vt
    size = float((s * np.diag(flip)).sum() / ((a - ca) ** 2).sum()) if sized else 1.0
    out[:3, :3] = size * turn
    out[:3, 3] = cb - size * turn @ ca
    return out


def move(t: Any, x: Any) -> Any:
    return x @ t[:3, :3].T + t[:3, 3]


def robust(a: Any, b: Any, sized: bool = False) -> Any:
    keep = np.ones(len(a), bool)
    t = np.eye(4)
    for _ in range(15):
        t = fit(a[keep], b[keep], sized)
        d = np.linalg.norm(move(t, a) - b, axis=1)
        keep = d <= max(3 * np.median(d), 0.01)
    return t


def pair_inliers(a: Any, b: Any, rng: Any) -> Any:
    """Matches of one photo pair that one rigid move explains."""
    best = np.zeros(len(a), bool)
    for _ in range(200):
        i = rng.choice(len(a), 3, replace=False)
        t = fit(a[i], b[i])
        ok = np.linalg.norm(move(t, a) - b, axis=1) < AGREE_M
        if ok.sum() > best.sum():
            best = ok
    return best


class Model:
    def __init__(self, vertices: Any, faces: Any) -> None:
        import open3d as o3d

        self.v, self.f = np.asarray(vertices, float), np.asarray(faces, np.int64)
        self.scene = o3d.t.geometry.RaycastingScene()
        self.scene.add_triangles(
            o3d.core.Tensor(self.v.astype(np.float32)), o3d.core.Tensor(self.f.astype(np.uint32))
        )
        self.o3d = o3d

    def distance(self, photo: Photo, xy: Any) -> Any:
        """Camera z of the surface behind pixels, through the camera the model was made with."""
        ray = np.column_stack([xy, np.ones(len(xy))]) @ np.linalg.inv(photo.k).T
        world = ray @ photo.pose[:3, :3].T
        start = np.broadcast_to(photo.pose[:3, 3], world.shape)
        hit = self.scene.cast_rays(
            self.o3d.core.Tensor(np.hstack([start, world]).astype(np.float32))
        )
        return ray, hit["t_hit"].numpy().astype(float)

    def sample(self, n: int, seed: int) -> tuple[Any, Any]:
        rng = np.random.default_rng(seed)
        a, b, c = (self.v[self.f[:, i]] for i in range(3))
        cross = np.cross(b - a, c - a)
        area = np.linalg.norm(cross, axis=1)
        i = rng.choice(len(area), n, p=area / area.sum())
        r, s = np.sqrt(rng.random(n))[:, None], rng.random(n)[:, None]
        return (1 - r) * a[i] + r * (1 - s) * b[i] + r * s * c[i], cross[i] / area[i, None]


def surface_gap(a: Any, b: Any, limit: float = REACH_M) -> tuple[Any, Any]:
    """Distance from each point of `a` to the plane of its like-facing neighbour in `b`, and
    which points of `a` have one."""
    (pa, na), (pb, nb) = a, b
    near, idx = cKDTree(pb).query(pa, k=8, distance_upper_bound=limit)
    got = np.isfinite(near)
    idx = np.where(got, idx, 0)
    alike = got & ((nb[idx] * na[:, None]).sum(2) > 0.8)
    first = alike.argmax(1)
    rows = np.arange(len(pa))
    ok = alike[rows, first]
    j = idx[rows, first]
    return ((pa - pb[j]) * nb[j]).sum(1)[ok], ok


def matches(mine: list[Photo], theirs: list[Photo], m: Model, t: Model, seed: int = 0) -> Any:
    """Rows: spot in `mine`'s scan, in `theirs`, the same two on the phones' paths, time of
    each photo, and the number of the photo pair."""
    rng = np.random.default_rng(seed)
    sift = cv2.SIFT_create(3000)
    kept: dict[int, Any] = {}

    def features(p: Photo) -> Any:
        if id(p) not in kept:
            kept[id(p)] = sift.detectAndCompute(p.grey, None)
        return kept[id(p)]

    out, tried = [], 0
    centres = np.array([p.pose[:3, 3] for p in theirs])
    ahead = np.array([p.pose[:3, 2] for p in theirs])
    for p in mine:
        far = np.linalg.norm(centres - p.pose[:3, 3], axis=1)
        facing = ahead @ p.pose[:3, 2]
        rank = np.where((far < NEAR_M) & (facing > FACING), far + 2 * (1 - facing), np.inf)
        for j in np.argsort(rank)[:PARTNERS]:
            if not np.isfinite(rank[j]):
                continue
            tried += 1
            q = theirs[j]
            (ka, da), (kb, db) = features(p), features(q)
            if da is None or db is None or len(db) < 2:
                continue
            good = [
                x[0]
                for x in cv2.BFMatcher().knnMatch(da, db, 2)
                if len(x) == 2 and x[0].distance < 0.75 * x[1].distance
            ]
            if len(good) < LEAST:
                continue
            xa = np.array([ka[g.queryIdx].pt for g in good])
            xb = np.array([kb[g.trainIdx].pt for g in good])
            (ra, za), (rb, zb) = m.distance(p, xa), t.distance(q, xb)
            ok = np.isfinite(za) & np.isfinite(zb) & (za < 6) & (zb < 6)
            if ok.sum() < LEAST:
                continue
            ca, cb = (ra * za[:, None])[ok], (rb * zb[:, None])[ok]
            a, b = move(p.pose, ca), move(q.pose, cb)
            good_ones = pair_inliers(a, b, rng)
            if good_ones.sum() < LEAST:
                continue
            n = int(good_ones.sum())
            out.append(
                np.column_stack(
                    [
                        a[good_ones],
                        b[good_ones],
                        move(p.phone, ca)[good_ones],
                        move(q.phone, cb)[good_ones],
                        np.full(n, p.time),
                        np.full(n, q.time),
                        np.full(n, len(out)),
                    ]
                )
            )
    return (np.vstack(out) if out else np.zeros((0, 15))), tried


def cells(where: Any, gap: Any, least: int) -> list[dict[str, Any]]:
    """By 1 m of floor (x, z)."""
    keys = np.floor(where[:, [0, 2]] / CELL_M).astype(int)
    rows = []
    for key in np.unique(keys, axis=0):
        here = (keys == key).all(1)
        if here.sum() >= least:
            rows.append({"x_z_m": (key * CELL_M).tolist(), **stats(gap[here])})
    return rows


def growth(distance: Any, gap: Any) -> list[dict[str, Any]]:
    """The gap in fifths of the distance from where a scan began."""
    if len(gap) < 50:
        return []
    edge = np.percentile(distance, np.linspace(0, 100, 6))
    which = np.clip(np.searchsorted(edge, distance, side="right") - 1, 0, 4)
    return [
        {"from_m": round(edge[i], 2), "to_m": round(edge[i + 1], 2), **stats(gap[which == i])}
        for i in range(5)
    ]


def describe(t: Any) -> dict[str, float]:
    size = float(np.cbrt(np.linalg.det(t[:3, :3])))
    turn = (np.trace(t[:3, :3] / size) - 1) / 2
    return {
        "turn_deg": round(float(np.degrees(np.arccos(np.clip(turn, -1, 1)))), 3),
        "size": round(size, 4),
        "shift_at_origin_cm": (100 * t[:3, 3]).round(2).tolist(),
    }


def bent(a: Any, b: Any, where: Any, k: int = 100, soft_m: float = 0.5) -> Any:
    """`where` moved as the matches near it say: what a joint solve could at best do."""
    far, i = cKDTree(a).query(where, k=min(k, len(a)))
    w = np.exp(-0.5 * (far / soft_m) ** 2)[..., None] + 1e-9
    return where + ((b - a)[i] * w).sum(1) / w.sum(1)


def report(
    mine: list[Photo], theirs: list[Photo], m: Model, t: Model, samples: int = 100_000
) -> dict[str, Any]:
    """`mine` (the newer scan) against `theirs`, both already in the place's frame."""
    rows, tried = matches(mine, theirs, m, t)
    out: dict[str, Any] = {
        "photos": [len(mine), len(theirs)],
        "pairs_tried": tried,
        "pairs_matched": len(np.unique(rows[:, 14])),
    }
    # The same measurement inside one scan: what it reads when nothing is wrong between scans.
    for name, own, model in (("newer", mine, m), ("older", theirs, t)):
        inside, _ = matches(own[::4], own[2::4], model, model)
        out[f"inside_{name}"] = stats(np.linalg.norm(inside[:, :3] - inside[:, 3:6], axis=1))
    mine_s, theirs_s = m.sample(samples, 1), t.sample(5 * samples, 2)
    gap, ok = surface_gap(mine_s, theirs_s)
    out["surface_overlap"] = round(float(ok.mean()), 3)
    out["surface"] = {"shown": stats(gap)}
    out["surface_cells"] = cells(mine_s[0][ok], gap, 1000)
    start, old = mine[0].pose[:3, 3], theirs[0].pose[:3, 3]
    out["surface_by_distance"] = growth(np.linalg.norm(mine_s[0][ok] - start, axis=1), gap)
    if len(np.unique(rows[:, 14])) < 10:
        return out
    a, b, pa, pb = (rows[:, i : i + 3] for i in (0, 3, 6, 9))
    d = np.linalg.norm(a - b, axis=1)
    # Halves by time of the newer scan, in blocks, so neighbours are not on both sides.
    span = np.ptp(rows[:, 12]) + 1e-6
    block = np.floor((rows[:, 12] - rows[:, 12].min()) / span * 10).astype(int)
    fold = block % 2 == 0
    held: dict[str, list[Any]] = {"rigid": [], "sized": [], "bent": []}
    for train in (fold, ~fold):
        test = ~train
        if train.sum() < 50 or test.sum() < 20:
            continue
        for name, sized in (("rigid", False), ("sized", True)):
            move_it = robust(a[train], b[train], sized)
            held[name].append(np.linalg.norm(move(move_it, a[test]) - b[test], axis=1))
        moved = bent(a[train], b[train], a[test])
        held["bent"].append(np.linalg.norm(moved - b[test], axis=1))
    out["photos_gap"] = {
        "shown": stats(d),
        "phone_paths": stats(np.linalg.norm(pa - pb, axis=1)),
        "phone_paths_best_rigid": stats(np.linalg.norm(move(robust(pa, pb), pa) - pb, axis=1)),
        **{f"held_out_{k}": stats(np.concatenate(v)) for k, v in held.items() if v},
    }
    out["shift_cm_xyz"] = (100 * np.median(b - a, axis=0)).round(2).tolist()
    out["photos_cells"] = cells(b, d, 50)
    out["by_distance_from_newer_start"] = growth(np.linalg.norm(a - start, axis=1), d)
    out["by_distance_from_older_start"] = growth(np.linalg.norm(b - old, axis=1), d)
    for name, sized in (("rigid", False), ("sized", True)):
        best = robust(a, b, sized)
        out[f"best_{name}"] = describe(best)
        after = (
            move(best, mine_s[0]),
            mine_s[1] @ (best[:3, :3] / np.cbrt(np.linalg.det(best[:3, :3]))).T,
        )
        moved_gap, _ = surface_gap(after, theirs_s)
        out["surface"][name] = stats(moved_gap)
        if not sized:
            corner = np.linalg.norm(move(best, a) - a, axis=1)
            out["rigid_moves_spots_cm"] = stats(corner)
    out["surface"]["bent"] = stats(surface_gap((bent(a, b, mine_s[0]), mine_s[1]), theirs_s)[0])
    return out
