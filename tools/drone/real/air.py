"""Static counterfactuals over actual accepted scan votes. See AIR.md."""

from collections import defaultdict
from itertools import product

import cv2
import numpy as np
from scipy.spatial import cKDTree

import air_plan
import faults
import score
from optics import keyview

SIZE = faults.SIZE


def directions(rotation, lens, depth, pixels):
    y, x = np.divmod(pixels, 640)
    uv = ((np.c_[x + 0.5, y + 0.5] / [640, 480]) - lens[2:]) / lens[:2]
    return rotation.apply(np.c_[uv, np.ones(len(x))]) * depth[y, x, None]


def qualify(center, ray, relative):
    """center is relative to the camera, in the same axes as ray."""
    length = np.linalg.norm(ray, axis=1)
    unit = ray / length[:, None]
    along = (center * unit).sum(1)
    miss = np.linalg.norm(center - along[:, None] * unit, axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        exit_at = np.min(
            np.where(unit == 0, np.inf, (center + np.sign(unit) * SIZE / 2) / unit),
            axis=1,
        )
    good = (
        (along > 0)
        & (miss <= 0.03)
        & (length - exit_at >= 2 * relative * length + 0.02)
    )
    return good, miss


def stable(z):
    kernel = np.ones((3, 3), "u1")
    lo = cv2.erode(z, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    hi = cv2.dilate(z, kernel)
    return (lo > 0) & (hi - lo <= np.maximum(0.03, 0.03 * z))


def spreads(rec, mono, cells, trace):
    """Reduce rays by exposure, then measure angular spread per rechecked cell."""
    by_view = defaultdict(list)
    views = {
        np.frombuffer(blob, "<f8", 1)[0]: i for i, blob in enumerate(rec.keys[mono])
    }
    for cell, code in zip(cells, score.cell_id(cells), strict=True):
        if code in trace.get("dissent", ()):
            continue
        for t, _, ids in trace["votes"][code]:
            by_view[views[t]].append((cell, ids))
    evidence = defaultdict(list)
    for k, items in by_view.items():
        p, q, _, z = keyview(rec.keys[mono][k])
        pixels = np.concatenate([a for _, a in items])
        row = np.repeat(np.arange(len(items)), [len(a) for _, a in items])
        center = (np.array([c for c, _ in items]) + 0.5) * SIZE - p
        ray = directions(q, rec.intrinsics(True)[1], z, pixels)
        ok, miss = qualify(center[row], ray, 0.08 if mono else 0.02)
        if not mono:
            if hasattr(rec, "sensor"):
                # Source support on the actual cropped sensor grid.
                mask = cv2.resize(
                    stable(rec.sensor[k]).astype("u1"),
                    (640, 360),
                    interpolation=cv2.INTER_NEAREST_EXACT,
                )
                mask = np.pad(mask, ((60, 60), (0, 0)))
            else:
                mask = stable(z)
            ok &= mask.ravel()[pixels].astype(bool)
        good = np.flatnonzero(ok)
        if not len(good):
            continue
        order = good[np.lexsort((pixels[good], miss[good], row[good]))]
        chosen = order[np.r_[True, np.diff(row[order]) != 0]]
        for j in chosen:
            i = row[j]
            pair = None
            if mono:
                partner = int(rec.partners[k].ravel()[pixels[j]])
                if partner < 0 or partner == k:
                    raise ValueError("missing pair")
                pair = tuple(sorted((k, partner)))
            evidence[items[i][0]].append((center[i], pair))
    return {cell: spread(values) for cell, values in evidence.items()}


def spread(values):
    vec = np.array([v for v, _ in values])
    vec = vec / np.linalg.norm(vec, axis=1, keepdims=True)
    a, b = np.triu_indices(len(vec), 1)
    if values[0][1] is not None:
        pairs = np.array([p for _, p in values])
        valid = np.any(pairs[a] != pairs[b], axis=1)
        a, b = a[valid], b[valid]
    if not len(a):
        return len(vec), None
    return len(vec), float(
        np.degrees(np.arccos(np.clip((vec[a] * vec[b]).sum(1).min(), -1, 1)))
    )


def adjacent(free, blocked):
    if not blocked or not free:
        return set()
    cells = list(free)
    dist = cKDTree(list(blocked)).query(cells, p=np.inf)[0]
    return {c for c, r in zip(cells, dist, strict=True) if r <= 1}


def policies(free, near, mono, support):
    yield "current", free, 0, 0
    yield "simple", free - near, 0, 0
    untouched = set() if mono else free - near
    for name, n, angle in air_plan.CANDIDATES:
        yield (
            name,
            untouched
            | {
                c
                for c, (v, a) in support.items()
                if v >= n and a is not None and a >= angle
            },
            n,
            angle,
        )


def components(solid):
    """26-connected surface proxy on reference codes, without allocating a world grid."""
    shifts = score.cell_id(list(product((-1, 0, 1), repeat=3))).tolist()
    remaining = set(solid)
    labels = {}
    count = 0
    while remaining:
        stack = [remaining.pop()]
        while stack:
            c = stack.pop()
            labels[c] = count
            for shift in shifts:
                k = c + shift
                if k in remaining:
                    stack.append(k)
                    remaining.remove(k)
        count += 1
    return labels, count


def evaluate(rec, mono, initial, trace, references):
    near = adjacent(initial, trace["blocked"])
    support = spreads(rec, mono, list(initial if mono else near), trace)
    surface = {}
    codes = score.cell_id(list(initial))
    for name, solid in references.items():
        labels, total = components(solid)
        surface[name] = (
            total,
            {c: labels[k] for c, k in zip(initial, codes, strict=True) if k in solid},
        )
    result = {}
    original_hull = faults.local_hull(initial)
    for name, opened, n, angle in policies(initial, near, mono, support):
        hull = original_hull if opened == initial else faults.local_hull(opened)
        row = result[name] = {
            "free": len(opened),
            "lost": len(initial) - len(opened),
            "hull": len(hull),
            "hull_lost": len(original_hull) - len(hull),
            "views": n,
            "angle_deg": angle,
        }
        for ref, (total, bad) in surface.items():
            remaining = opened & bad.keys()
            rivals = [
                a
                for cell in bad
                if cell in support
                for v, a in [support[cell]]
                if n and v >= n and a is not None
            ]
            row[ref] = {
                "wrong": len(remaining),
                "hull_wrong": len(hull & remaining),
                "surfaces": total,
                "wrong_surfaces": len({bad[c] for c in remaining}),
                "challengers": len(rivals),
                "gap_deg": round(angle - max(rivals), 5) if rivals else None,
            }
    return result
