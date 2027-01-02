"""The latest state of a place: the newest scan, plus the older pieces that still hold.

    python latest_state.py newer.npz older.npz [--spots spots.npz] [--out folder]

Each scan's .npz, all in ONE place frame, metres, +Y up:
  v (V,3), f (F,3)      its finished surface
  k (N,3,3), pose (N,4,4) its cameras, to the place: x right, y down, z ahead
  photo (N,h,w,3) uint8, without lens bend; k belongs to this size
  full                  width of the full-size photo in pixels
and for the newer scan also what its photos measured:
  depth (N,h,w) uint16 millimetres, 0 = nothing measured, same size as photo
spots.npz: a (M,3) in the newer scan, b (M,3) the same spots in the older one.

Every older triangle gets one answer:
  replaced   the newer scan built this surface itself
  confirmed  the newer photos still measure it there, but its model lost it: kept
  gone       several newer photos measure clearly past it: to history
  unseen     no evidence either way: kept, with the older date
  unfilmed   the older model made it up: its own photos never saw it from the front: dropped
So a part has two dates: when it was captured, and when it was last confirmed there.
The older scan is bent to meet the newer one: by the matched spots, then by the surfaces
both built. The newer one is never bent.

Where shape and look are unchanged and the older photos saw it more sharply, the newer
surface is painted from the older photos: `sharper`, per newer triangle. Older pieces of
surface laid into the newer one left ragged edges on the first real pair.
Prints numbers only. --out writes labels.npz and a surface coloured by date.
"""

import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import open3d as o3d
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

REPLACED, CONFIRMED, GONE, UNSEEN, UNFILMED = range(5)
NAMES = ["replaced", "confirmed", "gone", "unseen"]  # Unfilmed is taken out before these.
KEPT = (CONFIRMED, UNSEEN)
SAME_M = 0.03  # This close to the newer surface is the newer surface.
SHADOW_M = 0.10  # A layer this close to it, facing alike, is the same wall again.
VIEWS = 3  # Photos that must measure past a piece before it is gone.
APART_M = 0.10  # ... from places at least this far apart.
CELL_M = 0.05  # Answers are given per 5 cm of surface, not per triangle.
SPECK_M2 = 0.01
SHEET_M2 = 0.02  # Smaller surface its own photos never saw is left in.
CRUMB_M2 = 0.05  # Unseen leftovers this small beside replaced surface are its border.
SHARPER_X = 1.5  # Times the pixels per cm before the older surface is worth keeping.
PATCH_M2 = 0.03  # ... and only in patches this large, or the room becomes a quilt.
LOOK_M = 0.10  # The look is compared per patch of this size.


def triangles(v, f):
    a, b, c = (v[f[:, i]] for i in range(3))
    n = np.cross(b - a, c - a)
    size = np.linalg.norm(n, axis=1)
    return (a + b + c) / 3, n / np.maximum(size, 1e-12)[:, None], size / 2


def facing_of(normal):
    """Which of six ways a face looks."""
    main = np.abs(normal).argmax(1)
    return main * 2 + (normal[np.arange(len(normal)), main] > 0)


def calm(centre, normal, area, side=0.1):
    """Normals of the surface, not of its roughness: averaged per 10 cm, alike faces only."""
    key = np.column_stack([np.floor(centre / side).astype(int), facing_of(normal)])
    cell = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    total = np.stack([np.bincount(cell, area * normal[:, i]) for i in range(3)], 1)
    total /= np.maximum(np.linalg.norm(total, axis=1), 1e-12)[:, None]
    return total[cell]


def scene(v, f):
    out = o3d.t.geometry.RaycastingScene(nthreads=4)
    out.add_triangles(v.astype(np.float32), f.astype(np.uint32))
    return out


def nearest(model, normals, points):
    """Distance to the newer surface, and the cosine between the two faces."""
    hit = model.compute_closest_points(points.astype(np.float32), nthreads=4)
    at = hit["points"].numpy()
    return np.linalg.norm(at - points, axis=1), hit["primitive_ids"].numpy().astype(int), at


def evidence(new, points):
    """Per point: photos that measure it there, photos that measure past it, and how far
    apart the latter stood."""
    agree, past = np.zeros((2, len(points)), np.int32)
    low, high = np.full((len(points), 3), np.inf), np.full((len(points), 3), -np.inf)
    for k, pose, depth in zip(new["k"], new["pose"], new["depth"]):
        local = (points - pose[:3, 3]) @ pose[:3, :3]
        z = local[:, 2]
        ahead = z > 0.15
        x = np.full(len(z), -1)
        y = np.full(len(z), -1)
        x[ahead] = np.rint(local[ahead, 0] / z[ahead] * k[0, 0] + k[0, 2])
        y[ahead] = np.rint(local[ahead, 1] / z[ahead] * k[1, 1] + k[1, 2])
        h, w = depth.shape
        i = np.flatnonzero((x >= 1) & (x < w - 1) & (y >= 1) & (y < h - 1) & (z < 6))
        if not len(i):
            continue
        # Of the 3 x 3 pixels round it: an edge must not count as a hole.
        near = (
            np.stack(
                [depth[y[i] + dy, x[i] + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)]
            ).astype(np.float32)
            / 1000
        )
        # Most of them measured, and every measured one past it.
        known = ((near > 0).sum(0) >= 5) & (near[4] > 0)
        off = near - z[i]
        agree[i] += (np.abs(off) < np.maximum(SAME_M, 0.01 * z[i])).any(0) & (near[4] > 0)
        seen = known & ((off > np.maximum(0.06, 0.03 * z[i])) | (near == 0)).all(0)
        past[i[seen]] += 1
        low[i[seen]] = np.minimum(low[i[seen]], pose[:3, 3])
        high[i[seen]] = np.maximum(high[i[seen]], pose[:3, 3])
    return agree, past, np.where(past > 0, np.linalg.norm(high - low, axis=1), 0)


def looks(scan, points, normal, own):
    """What a scan's photos show at each point: pixels per cm (third best photo) and the
    colour there, the middle of the five sharpest photos."""
    n = len(points)
    best = np.zeros((n, 5), np.float32)
    colour = np.full((n, 5, 3), np.nan, np.float32)
    scale = float(scan["full"]) / scan["photo"].shape[2]
    for k, pose, photo in zip(scan["k"], scan["pose"], scan["photo"]):
        h, w = photo.shape[:2]
        local = (points - pose[:3, 3]) @ pose[:3, :3]
        z = np.where(local[:, 2] > 0.15, local[:, 2], np.nan)
        with np.errstate(invalid="ignore"):
            x = local[:, 0] / z * k[0, 0] + k[0, 2]
            y = local[:, 1] / z * k[1, 1] + k[1, 2]
            i = np.flatnonzero((x >= 1) & (x < w - 2) & (y >= 1) & (y < h - 2) & (z < 6))
        if not len(i):
            continue
        ray = points[i] - pose[:3, 3]
        far = np.linalg.norm(ray, axis=1)
        ray /= far[:, None]
        facing = np.abs((ray * normal[i]).sum(1))
        detail = k[0, 0] * scale * facing / (100 * z[i])
        better = detail > best[i, 4]
        i, ray, far, detail = i[better], ray[better], far[better], detail[better]
        if not len(i):
            continue
        start = np.broadcast_to(pose[:3, 3], ray.shape)
        hit = own.cast_rays(np.hstack([start, ray]).astype(np.float32), nthreads=4)["t_hit"].numpy()
        seen = hit > far - np.maximum(0.03, 0.01 * far)
        i, detail = i[seen], detail[seen]
        at = np.rint(x[i]).astype(int), np.rint(y[i]).astype(int)
        best[i, 4], colour[i, 4] = detail, photo[at[1], at[0]]
        order = np.argsort(-best[i], axis=1, kind="stable")
        best[i] = np.take_along_axis(best[i], order, 1)
        colour[i] = np.take_along_axis(colour[i], order[..., None], 1)
    with np.errstate(all="ignore"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            middle = np.nanmedian(colour, axis=1)
    return best[:, 2], middle


def filmed(scan, v, f):
    """Triangles a scan's own photos saw from the front. The rest is a model's guess: a loose
    sheet, or a lid over a place nobody filmed."""
    centre, normal, area = triangles(v, f)
    own, times, smooth = scene(v, f), np.zeros(len(f), int), calm(centre, normal, area)
    h, w = scan["photo"].shape[1:3]
    for k, pose in zip(scan["k"], scan["pose"]):
        ray = centre - pose[:3, 3]
        local = ray @ pose[:3, :3]
        far = np.linalg.norm(ray, axis=1)
        ray /= far[:, None]
        z = np.where(local[:, 2] > 0.1, local[:, 2], np.nan)
        with np.errstate(invalid="ignore"):
            x = local[:, 0] / z * k[0, 0] + k[0, 2]
            y = local[:, 1] / z * k[1, 1] + k[1, 2]
            i = np.flatnonzero((x >= 0) & (x < w) & (y >= 0) & (y < h) & (z < 8))
        i = i[((ray[i] * smooth[i]).sum(1) < -0.05) & (times[i] < 2)]
        start, clear = np.zeros(len(i)), np.zeros(len(i), bool)
        near = far[i] - np.maximum(0.03, 0.01 * far[i])
        left = np.arange(len(i))
        # A sheet met from behind is itself made up and hides nothing: look on past it.
        for _ in range(3):
            if not len(left):
                break
            at = pose[:3, 3] + start[left, None] * ray[i[left]]
            hit = own.cast_rays(np.hstack([at, ray[i[left]]]).astype(np.float32), nthreads=4)
            t = hit["t_hit"].numpy() + start[left]
            done = t > near[left]
            clear[left[done]] = True
            face = hit["primitive_ids"].numpy()[~done].astype(int)
            left, t = left[~done], t[~done]
            behind = (ray[i[left]] * smooth[face]).sum(1) > 0.1
            left = left[behind]
            start[left] = t[behind] + 0.002
        times[i] += clear
    key = np.column_stack([np.floor(centre / CELL_M).astype(int), facing_of(normal)])
    cell = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    share = np.bincount(cell, area * (times >= 2)) / (np.bincount(cell, area) + 1e-12)
    seen = share[cell] > 0.2
    # Small unseen bits are creases and edges of real things, not sheets.
    a, b, _ = neighbours(f)
    which = pieces(~seen, a, b, len(f))
    size = np.bincount(which[~seen], area[~seen], len(f))
    return seen | (size[which] < SHEET_M2)


def same_look(points, facing, area, mine, theirs):
    """Whether two pictures of the same surface agree, per 10 cm patch. Light differs between
    scans: each colour may be brighter or darker by one factor, as the metre round it is."""
    key = np.column_stack([np.floor(points / LOOK_M).astype(int), facing])
    cell = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    known = np.isfinite(mine).all(1) & np.isfinite(theirs).all(1)
    w = area * known
    count = cell.max() + 1
    total = np.bincount(cell, w, count)
    ok = total > 0.3 * np.bincount(cell, area, count)

    def mean(x):
        return np.stack(
            [np.bincount(cell, w * np.nan_to_num(x[:, c]), count) for c in range(x.shape[1])], 1
        ) / (total[:, None] + 1e-12)

    a, b = np.log(mine + 8), np.log(theirs + 8)
    ma, mb, where = mean(a), mean(b), mean(np.nan_to_num(points, nan=0))
    # The light: the typical step between the two scans within a metre.
    use = np.flatnonzero(ok)
    light = np.zeros_like(ma)
    if len(use):
        near = cKDTree(where[use]).query(where, k=min(60, len(use)), distance_upper_bound=1.0)[1]
        step = np.vstack([(ma - mb)[use], np.full(3, np.nan)])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            light = np.nan_to_num(np.nanmedian(step[near], axis=1))
    off = np.abs(ma - mb - light).max(1)
    # The pattern inside the patch: brightness, as both saw it.
    ga, gb = a.mean(1, keepdims=True), b.mean(1, keepdims=True)
    da, db = ga - mean(ga)[cell], gb - mean(gb)[cell]
    va, vb, both = (np.sqrt(mean(da**2)[:, 0]), np.sqrt(mean(db**2)[:, 0]), mean(da * db)[:, 0])
    marked = np.maximum(va, vb) > 0.08
    alike = both > 0.5 * va * vb
    faded = np.minimum(va, vb) < 0.35 * np.maximum(va, vb)
    # Blank wall gains nothing from a sharper photo, and the other light would show on it.
    return (ok & (off < 0.25) & marked & alike & ~faded)[cell]


def neighbours(f):
    """Pairs of triangles that share an edge."""
    edge = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    face = np.tile(np.arange(len(f)), 3)
    order = np.lexsort((edge[:, 1], edge[:, 0]))
    edge, face = edge[order], face[order]
    same = (edge[1:] == edge[:-1]).all(1)
    return face[:-1][same], face[1:][same], edge[1:][same]


def pieces(mask, a, b, n):
    """Connected groups of the marked triangles, by number, -1 elsewhere."""
    both = mask[a] & mask[b]
    graph = coo_matrix((np.ones(both.sum()), (a[both], b[both])), (n, n))
    which = connected_components(graph, directed=False)[1]
    which[~mask] = -1
    return which


def bend(points, spots, soft=0.5, k=100):
    """The older scan's points, moved as the matched spots near them say."""
    a, b = spots  # newer, older
    far, i = cKDTree(b).query(points, k=min(k, len(b)))
    w = np.exp(-0.5 * (far / soft) ** 2)
    # Far from every spot the move fades into the typical one, not into noise.
    usual = np.median(a - b, axis=0)
    move = (((a - b)[i] * w[..., None]).sum(1) + usual * 1.0) / (w.sum(1) + 1.0)[:, None]
    return points + move


def snap(new, v, f, reach=SHADOW_M, soft=0.35, rounds=2):
    """The older surface, moved to meet the newer one wherever both built the same thing.

    Each 10 cm of shared surface says how far to go along its own normal, as most of the
    surface round it does: a thin thing in front of a wall goes with the wall, not onto it.
    Away from shared surface the move fades out.
    """
    c2, n2, a2 = triangles(new["v"], new["f"])
    n2, model = calm(c2, n2, a2), scene(new["v"], new["f"])
    for _ in range(rounds):
        centre, normal, area = triangles(v, f)
        normal = calm(centre, normal, area)
        gap, face, at = nearest(model, n2, centre)
        move = ((at - centre) * normal).sum(1)
        ok = (gap < reach) & (np.abs(move) > 0.8 * gap) & ((normal * n2[face]).sum(1) > 0.8)
        ok |= (gap < 0.01) & ((normal * n2[face]).sum(1) > 0.8)
        if ok.sum() < 100:
            return v
        way = facing_of(normal)
        key = np.column_stack([np.floor(centre[ok] / 0.1).astype(int), way[ok]])
        cells, cell = np.unique(key, axis=0, return_inverse=True)
        cell = cell.ravel()
        w = np.bincount(cell, area[ok])

        def mean(x, cell=cell, w=w, ok=ok, area=area):
            return np.stack([np.bincount(cell, area[ok] * x[ok, i]) / w for i in range(3)], 1)

        where, n, m = mean(centre), mean(normal), mean(move[:, None].repeat(3, 1))[:, 0]
        n /= np.linalg.norm(n, axis=1, keepdims=True)
        settled = m.copy()
        for g in range(6):
            i = np.flatnonzero(cells[:, 3] == g)
            if len(i):
                near = cKDTree(where[i]).query(where[i], k=min(40, len(i)))[1].reshape(len(i), -1)
                settled[i] = np.median(m[i][near], axis=1)
        # One small system per 10 cm: walls, floor and ceiling each hold their own direction.
        node, back = np.unique(np.floor(v / 0.1).astype(int), axis=0, return_inverse=True)
        place = (node + 0.5) * 0.1
        far, j = cKDTree(where).query(place, k=min(120, len(where)))
        g = np.exp(-0.5 * (far / soft) ** 2)
        left = np.einsum("pk,pki,pkj->pij", g, n[j], n[j]) + 0.5 * np.eye(3)
        right = np.einsum("pk,pki,pk->pi", g, n[j], settled[j])
        step = np.linalg.solve(left, right[..., None])[..., 0]
        # Between the nodes, smoothly.
        far, j = cKDTree(place).query(v, k=min(8, len(place)))
        g = np.exp(-0.5 * (far / 0.08) ** 2) + 1e-9
        v = v + (step[j] * g[..., None]).sum(1) / g.sum(1)[:, None]
    return v


def classify(new, old_v, old_f):
    centre, normal, area = triangles(old_v, old_f)
    c2, n2, a2 = triangles(new["v"], new["f"])
    new_normal, smooth = calm(c2, n2, a2), calm(centre, normal, area)
    gap, face, at = nearest(scene(new["v"], new["f"]), new_normal, centre)
    # Behind or in front of it, not beside its edge, where nothing takes over.
    layer = np.abs(((at - centre) * smooth).sum(1)) > 0.7 * gap
    alike = (smooth * new_normal[face]).sum(1)
    agree, past, apart = evidence(new, centre)

    # One answer per 5 cm of like-facing surface, weighed by area.
    facing = np.abs(normal).argmax(1) * 2 + (
        np.take_along_axis(normal, np.abs(normal).argmax(1)[:, None], 1)[:, 0] > 0
    )
    key = np.column_stack([np.floor(centre / CELL_M).astype(int), facing])
    cell = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    total = np.bincount(cell, area) + 1e-12

    def share(x):
        return (np.bincount(cell, area * x) / total)[cell]

    built = share((gap < SAME_M) | ((gap < SHADOW_M) & layer & (alike > 0.7)))
    same = share(gap < SAME_M)
    through = share((past >= VIEWS) & (apart >= APART_M) & (past > 2 * agree))
    there = share((agree >= VIEWS) & (agree > 2 * past))
    label = np.full(len(old_f), UNSEEN)
    label[there > 0.5] = CONFIRMED
    label[through > 0.5] = GONE
    label[(built > 0.5) & ~((there > 0.5) & (same < 0.2))] = REPLACED

    # The far side of a thing that is gone, which no photo could see past, goes with it.
    a, b, _ = neighbours(old_f)
    rest = label == UNSEEN
    which = pieces(rest, a, b, len(old_f))
    side = np.concatenate([a[rest[a] & ~rest[b]], b[rest[b] & ~rest[a]]])
    beyond = np.concatenate([b[rest[a] & ~rest[b]], a[rest[b] & ~rest[a]]])
    edges = np.bincount(which[side], minlength=len(old_f))
    lost = np.bincount(which[side], label[beyond] == GONE, len(old_f))
    size = np.bincount(which[rest], area[rest], len(old_f))
    drop = (lost > 0.6 * np.maximum(edges, 1)) & (size < 1.0)
    label[rest & drop[which]] = GONE

    # Specks left between replaced parts are noise of the border, not things.
    a, b, _ = neighbours(old_f)
    kept = np.isin(label, KEPT)
    which = pieces(kept, a, b, len(old_f))
    size = np.bincount(which[kept], area[kept], len(old_f))
    label[kept & (size[which] < SPECK_M2)] = REPLACED
    rest = label == UNSEEN
    which = pieces(rest, a, b, len(old_f))
    side = np.concatenate([a[rest[a] & ~rest[b]], b[rest[b] & ~rest[a]]])
    beyond = np.concatenate([b[rest[a] & ~rest[b]], a[rest[b] & ~rest[a]]])
    touch = np.bincount(which[side], label[beyond] == REPLACED, len(old_f)) > 0
    size = np.bincount(which[rest], area[rest], len(old_f))
    label[rest & (touch[which] & (size[which] < CRUMB_M2))] = REPLACED
    return label, (agree, past, gap)


def doubled(v, f, other_v, other_f):
    """Square metres of one surface with a like-facing second layer 1.5 to 10 cm off."""
    if not len(f):
        return 0.0
    centre, normal, area = triangles(v, f)
    other = scene(other_v, other_f)
    n2 = triangles(other_v, other_f)[1]
    found = np.zeros(len(f), bool)
    for way in (1, -1):
        ray = np.hstack([centre + way * normal * 0.015, way * normal]).astype(np.float32)
        hit = other.cast_rays(ray, nthreads=4)
        t = hit["t_hit"].numpy()
        ok = np.isfinite(t) & (t < 0.085)
        i = np.flatnonzero(ok)
        found[i] |= (normal[i] * n2[hit["primitive_ids"].numpy()[i].astype(int)]).sum(1) > 0.8
    # A touching layer is not a second one.
    gap = nearest(other, n2, centre)[0]
    return float(area[found & (gap > 0.015)].sum())


def seams(v, f, label, new_scene, new_normal, on=False):
    """Distance from the edge of what is kept to the newer surface that takes over there.
    With `on`, only where the newer one goes on the same way, not where it meets at an angle."""
    a, b, edge = neighbours(f)
    kept = np.isin(label, KEPT)
    border = kept[a] != kept[b]
    beside = np.where(kept[a], label[b], label[a])
    edge = edge[border & (beside == REPLACED)]
    if not len(edge):
        return None
    middle = v[edge].mean(1)
    gap, face, at = nearest(new_scene, new_normal, middle)
    metres = np.linalg.norm(v[edge[:, 0]] - v[edge[:, 1]], axis=1).sum()
    if on:
        own = calm(*triangles(v, f))[np.where(kept[a], a, b)[border & (beside == REPLACED)]]
        keep = (own * new_normal[face]).sum(1) > 0.7
        if not keep.any():
            return None
        metres = np.linalg.norm(v[edge[keep, 0]] - v[edge[keep, 1]], axis=1).sum()
        edge, middle, gap, face, at = edge[keep], middle[keep], gap[keep], face[keep], at[keep]
    step = np.abs(((at - middle) * new_normal[face]).sum(1))
    open_ = np.sqrt(np.maximum(gap**2 - step**2, 0))
    return {
        "edges": len(edge),
        "metres": metres,
        **{
            f"{n}{q}Cm": 100 * np.quantile(x, q / 100)
            for n, x in (("step", step), ("open", open_))
            for q in (50, 90)
        },
    }


def plant(new, old_v, old_f, n=40, side=0.4, seed=0):
    """Boxes that were never there, in the older scan, where the newer one has free space:
    the share of their surface called gone, and called unseen. Replaced or confirmed is wrong."""
    rng = np.random.default_rng(seed)
    low, high = np.quantile(new["v"], [0.05, 0.95], axis=0)
    spots = rng.uniform(low + side / 2, high - side / 2, (4000, 3))
    free = scene(new["v"], new["f"]).compute_distance(spots.astype(np.float32), nthreads=4).numpy()
    spots = spots[free > side * 0.9]
    spots = spots[:n]
    if not len(spots):
        return {"boxes": 0}
    box = o3d.geometry.TriangleMesh.create_box(side, side, side).subdivide_midpoint(4)
    v, f = np.asarray(box.vertices) - side / 2, np.asarray(box.triangles)
    vs = np.concatenate([v + p for p in spots])
    fs = np.concatenate([f + i * len(v) for i in range(len(spots))])
    label = classify(new, np.concatenate([old_v, vs]), np.concatenate([old_f, fs + len(old_v)]))[0]
    label = label[len(old_f) :].reshape(len(spots), -1)
    return {
        "boxes": len(spots),
        **{f"{name}Percent": 100 * (label == i).mean() for i, name in enumerate(NAMES)},
        "boxesMostlyGone": int(((label == GONE).mean(1) > 0.5).sum()),
    }


def sharper(new, old, old_v, old_f):
    """Newer triangles whose shape and look did not change and which the older photos saw
    more sharply: these are painted from the older photos."""
    centre, normal, area = triangles(new["v"], new["f"])
    gap = nearest(scene(old_v, old_f), None, centre)[0]
    fine_new, colour_new = looks(new, centre, normal, scene(new["v"], new["f"]))
    # Through the older model, so that an older thing in the way hides what is behind it.
    fine_old, colour_old = looks(old, centre, normal, scene(old_v, old_f))
    facing = facing_of(normal)
    key = np.column_stack([np.floor(centre / CELL_M).astype(int), facing])
    cell = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    total = np.bincount(cell, area) + 1e-12

    def most(x):
        return ((np.bincount(cell, area * x) / total) > 0.5)[cell]

    good = most(gap < SAME_M) & most((fine_old > SHARPER_X * np.maximum(fine_new, 1e-6)))
    good &= same_look(centre, facing, area, colour_new, colour_old)
    a, b, _ = neighbours(new["f"])
    which = pieces(good, a, b, len(new["f"]))
    size = np.bincount(which[good], area[good], len(new["f"]))
    return good & (size[which] >= PATCH_M2)


def latest(new, old, spots=None):
    """Labels for the older triangles, the older vertices as bent, and the numbers."""
    report = {}
    new_scene = scene(new["v"], new["f"])
    new_normal = calm(*triangles(new["v"], new["f"]))
    everything = np.full(len(old["f"]), UNFILMED)
    real = filmed(old, old["v"], old["f"]) if "photo" in old else np.ones(len(old["f"]), bool)
    size = triangles(old["v"], old["f"])[2]
    report["olderUnfilmedM2"] = size[~real].sum()
    report["olderUnfilmedPercent"] = 100 * size[~real].sum() / size.sum()
    old = {**old, "f": old["f"][real]}
    bent = bend(old["v"], spots) if spots is not None and len(spots[0]) > 50 else old["v"]
    met = snap(new, bent, old["f"])
    report["snapMovedCm"] = {
        str(q): 100 * np.quantile(np.linalg.norm(met - bent, axis=1), q / 100) for q in (50, 90)
    }
    for name, v in (("bent", bent), ("bentAndMet", met)):
        label, _ = classify(new, v, old["f"])
        area = triangles(v, old["f"])[2]
        kept = np.isin(label, KEPT)
        a, b, _ = neighbours(old["f"])
        which = pieces(label == GONE, a, b, len(label))
        size = np.bincount(which[label == GONE], area[label == GONE])
        report[name] = {
            "olderM2": area.sum(),
            **{
                f"{n}Percent": 100 * area[label == i].sum() / area.sum()
                for i, n in enumerate(NAMES)
            },
            "gonePiecesOver100cm2": int((size > 0.01).sum()),
            "goneLargestM2": sorted(size[size > 0.01].tolist(), reverse=True)[:8],
            "doubledBothShownM2": doubled(v, old["f"], new["v"], new["f"]),
            "doubledLatestM2": doubled(v, old["f"][kept], new["v"], new["f"]),
            "seam": seams(v, old["f"], label, new_scene, new_normal),
            "seamWhereItGoesOn": seams(v, old["f"], label, new_scene, new_normal, True),
        }
    size = triangles(new["v"], new["f"])[2].sum()
    rest = area[kept].sum()
    report["latest"] = {
        "newerShownM2": size,
        "olderKeptM2": rest,
        "newerSharePercent": 100 * size / (size + rest),
    }
    report["planted"] = plant(new, met, old["f"])
    fine = np.zeros(len(new["f"]), bool)
    if "photo" in old and "photo" in new:
        # Each older camera moves with its own place.
        seen = {**old, "pose": old["pose"].copy()}
        if spots is not None and len(spots[0]) > 50:
            seen["pose"][:, :3, 3] = bend(old["pose"][:, :3, 3], spots)
        fine = sharper(new, seen, met, old["f"])
    report["latest"]["newerPaintedFromOlderPercent"] = (
        100 * triangles(new["v"], new["f"])[2][fine].sum() / size
    )
    everything[real] = label
    return everything, met, fine, report


def rounded(x):
    if isinstance(x, dict):
        return {k: rounded(v) for k, v in x.items()}
    if isinstance(x, list):
        return [rounded(v) for v in x]
    return round(float(x), 3) if isinstance(x, float | np.floating) else x


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("newer")
    parser.add_argument("older")
    parser.add_argument("--spots")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    new, old = (dict(np.load(p)) for p in (args.newer, args.older))
    spots = None
    if args.spots:
        with np.load(args.spots) as z:
            spots = z["a"].astype(float), z["b"].astype(float)
    label, met, fine, report = latest(new, old, spots)
    print(json.dumps(rounded(report), indent=1))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            args.out / "labels.npz", label=label.astype(np.uint8), older=met, sharper=fine
        )
        kept = np.isin(label, KEPT)
        # Separate corners, so that each triangle keeps one flat colour.
        colour = np.array([[0.9, 0.9, 0.9], [0.2, 0.6, 0.9], [0.9, 0.2, 0.2], [0.95, 0.65, 0.1]])
        v = np.concatenate([new["v"][new["f"]].reshape(-1, 3), met[old["f"][kept]].reshape(-1, 3)])
        c = np.concatenate(
            [
                np.repeat(np.where(fine[:, None], [0.3, 0.75, 0.4], 0.8), 3, 0),
                np.repeat(colour[label[kept]], 3, 0),
            ]
        )
        mesh = o3d.geometry.TriangleMesh(
            o3d.utility.Vector3dVector(v),
            o3d.utility.Vector3iVector(np.arange(len(v)).reshape(-1, 3)),
        )
        mesh.vertex_colors = o3d.utility.Vector3dVector(c)
        o3d.io.write_triangle_mesh(str(args.out / "by-date.ply"), mesh)


if __name__ == "__main__":
    main()
