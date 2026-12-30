"""The phone's path, put right part by part from its LiDAR before anything is solved with it.

ARKit's positions can be short by a different amount in each part of a scan: one real scan
needed 1.42 times the movement in its first half and 1.11 in its second. One factor for the
whole scan cannot repair that, and the camera solve is held to these positions, so the same
wall came out in two places.

LiDAR depth is metric on its own. Two frames that see the same surface therefore say how far
the phone really moved between them. This lays every such pair on each other at once:

1. `_stretch`: one factor per step of the path, neighbours alike, from pairs near in time
   first and then from pairs that come back to a place;
2. `_settle`: every camera free, held to that path, to the phone's own turning (which is
   good) and to gravity.

One pair in `HELD_OUT` is never used to fit. The new path is returned only when those pairs lie on
each other clearly better than before; otherwise the phone's own is, with the reason.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

import capture_bundle as bundle
import fill_depth

F64 = npt.NDArray[np.float64]
Pairs = list[tuple[int, int]]
#: When (s, on the log's clock), the turn and the shift of the world there.
Changes = list[tuple[float, F64, F64]]

#: Cameras this near and facing alike see the same surfaces.
FAR_M, FACING = 1.5, 0.6
#: Pairs compared at most, near in time and coming back later, each.
MOST_PAIRS = 1500
#: Pairs within this many seconds count as near in time.
SOON_S = 6.0
HELD_OUT = 5
#: Every which LiDAR pixel is compared.
STEP = 29
MIN_POINTS = 60
#: Successive limits (m) on how far apart two surfaces may be and still be matched.
REACH = (0.3, 0.3, 0.2, 0.2, 0.12, 0.12, 0.08, 0.08)
FINE = (0.1, 0.1, 0.06, 0.06, 0.05, 0.05)
#: How sure one LiDAR comparison is, and how many neighbouring pixels err together.
SIGMA_M, ALIKE = 0.012, 25.0
#: A step's factor against 1, and against the next step's per metre of path between them.
LOOSE, SMOOTH = 0.3, 0.25
#: How well a corrected step is known: metres, and a share of its length; and the phone's
#: own turn in a second. From one frame to the next the phone is far better than a LiDAR
#: pixel: looser than this, its noise shook the cameras by more than the photos can match.
STEP_M, STEP_SHARE = 0.0005, 0.01
TURN_RAD, TILT_RAD = np.radians(0.03), np.radians(0.4)
#: Factors outside this are not a short path but a failed fit.
LEAST, MOST = 0.6, 1.9
#: A step's length counts as measured when the path this near it is known to this share.
AROUND_M, KNOWN = 0.3, 0.1
#: Share of the path that must be measured, and that may run into `LEAST` or `MOST`.
MEASURED, LIMITED = 0.5, 0.05
#: Points this far behind the other frame's surface are hidden by it and say nothing.
HIDDEN_M = 0.1
#: Pairs the new path may lose: surfaces pushed out of each other's sight are no proof.
KEPT = 0.8
#: The held-out pairs' median distance must fall to this share of what it was.
BETTER = 0.9
#: A path out by less than this (9 of 10 cameras, m) is left to the camera solve, which
#: moves cameras that far by itself. Measured: a scan from one spot, out by 3 cm, lost a
#: third of its matched points to the correction; one out by 12 cm gained.
LEAVE_M = 0.08
MIN_FRAMES, MIN_PAIRS = 10, 30


@dataclass(frozen=True)
class Look:
    """One frame's LiDAR in its camera: points, unit normals and the lens of that raster."""

    points: F64
    normals: F64
    good: npt.NDArray[np.bool_]
    focal: F64
    middle: F64


def look(depth: npt.NDArray[Any], sure: npt.NDArray[Any], focal: F64, middle: F64) -> Look:
    """`focal` and `middle` in LiDAR pixels."""
    depth = depth.astype(np.float32)
    good = fill_depth.trusted(depth, sure)
    height, width = depth.shape
    # The lens's curve is left out: it moves a LiDAR pixel by less than its own size.
    x, y = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    points = np.dstack(
        [(x - middle[0]) / focal[0] * depth, (y - middle[1]) / focal[1] * depth, depth]
    ).astype(np.float64)
    normals = np.cross(
        np.roll(points, -2, 1) - np.roll(points, 2, 1),
        np.roll(points, -2, 0) - np.roll(points, 2, 0),
    )
    length = np.linalg.norm(normals, axis=2)
    good[:2] = good[-2:] = False
    good[:, :2] = good[:, -2:] = False
    good &= length > 0
    normals /= np.maximum(length, 1e-12)[..., None]
    return Look(points, normals, good, focal, middle)


def _look(record: Mapping[str, Any], depth: npt.NDArray[Any], sure: npt.NDArray[Any]) -> Look:
    k = bundle.matrix(record["intrinsics"], 3)
    size = np.array([depth.shape[1] / record["imageWidth"], depth.shape[0] / record["imageHeight"]])
    return look(
        depth, sure, np.array([k[0, 0], k[1, 1]]) * size, np.array([k[0, 2], k[1, 2]]) * size
    )


def _spread(pairs: npt.NDArray[np.int64], most: int) -> npt.NDArray[np.int64]:
    if len(pairs) <= most:
        return pairs
    return np.asarray(pairs[np.unique(np.linspace(0, len(pairs) - 1, most).astype(int))])


def _pairs(centres: F64, turns: F64, times: F64) -> tuple[Pairs, Pairs]:
    """Pairs near in time, and pairs that come back to a place later."""
    apart = np.linalg.norm(centres[:, None] - centres[None], axis=2)
    alike = turns[:, 2] @ turns[:, 2].T
    later = np.abs(times[:, None] - times[None])
    see = np.triu((apart < FAR_M) & (alike > FACING), 1)
    soon = _spread(np.argwhere(see & (later <= SOON_S)), MOST_PAIRS)
    back = _spread(np.argwhere(see & (later > SOON_S)), MOST_PAIRS)
    return [(int(a), int(b)) for a, b in soon], [(int(a), int(b)) for a, b in back]


def _match(
    looks: Sequence[Look], turns: F64, centres: F64, a: int, b: int, reach: float
) -> tuple[F64, F64, F64] | None:
    """`a`'s points on `b`'s surfaces, in the world: points, normals and signed distances.

    `turns` are world to camera."""
    one, two = looks[a], looks[b]
    here = one.good.ravel().nonzero()[0][::STEP]
    p = one.points.reshape(-1, 3)[here] @ turns[a] + centres[a]
    n = one.normals.reshape(-1, 3)[here] @ turns[a]
    q = (p - centres[b]) @ turns[b].T
    front = q[:, 2] > 0.1
    p, n, q = p[front], n[front], q[front]
    u, v = np.floor(q[:, :2] / q[:, 2:] * two.focal + two.middle).astype(int).T
    height, width = two.good.shape
    on = (u >= 0) & (v >= 0) & (u < width) & (v < height)
    on[on] = two.good[v[on], u[on]]
    p, n, q = p[on], n[on], q[on]
    normal = two.normals[v[on], u[on]]
    off = ((q - two.points[v[on], u[on]]) * normal).sum(1)
    normal = normal @ turns[b]
    near = (np.abs(off) < reach) & ((n * normal).sum(1) > 0.7)
    if np.count_nonzero(near) < MIN_POINTS:
        return None
    return p[near], normal[near], off[near]


def _soft(off: F64, reach: float) -> F64:
    """Weights that fade to nothing at `reach`."""
    return np.asarray((1 - (off / reach) ** 2) ** 2 / (SIGMA_M**2 * ALIKE))


def _held(a: int, b: int) -> bool:
    """Whether a pair is only ever used to judge the result, however it comes to be listed."""
    return (a * 7919 ^ b * 104729) % HELD_OUT == 0


def _measured(evidence: F64, lengths: F64) -> npt.NDArray[np.bool_]:
    """The steps whose length the LiDAR says something about: known to `KNOWN` over the
    path within `AROUND_M`, or no further than that from one that is."""
    along = np.concatenate([[0.0], np.cumsum(lengths)])
    middle = (along[1:] + along[:-1]) / 2
    near = np.abs(middle[:, None] - middle[None]) <= AROUND_M
    known = np.einsum("ki,ij,kj->k", near * 1.0, evidence, near * 1.0) >= 1 / KNOWN**2
    return np.asarray((near & known[None]).any(1))


def _stretch(
    looks: Sequence[Look], turns: F64, centres: F64, times: F64
) -> tuple[F64, npt.NDArray[np.bool_], float]:
    """A factor for each step between neighbouring cameras, which of them were measured (the
    others keep the phone's length), and the share of the path that ran into the limits."""
    steps = np.diff(centres, axis=0)
    lengths = np.linalg.norm(steps, axis=1)
    count = len(steps)
    factors, measured = np.ones(count), np.ones(count, bool)
    prior = np.eye(count) / LOOSE**2 / count
    between = np.maximum((lengths[1:] + lengths[:-1]) / 2, 0.01)
    for k, metres in enumerate(between):
        sure = 1 / (SMOOTH**2 * metres)
        prior[k : k + 2, k : k + 2] += sure * np.array([[1, -1], [-1, 1]])
    for turn, reach in enumerate(REACH):
        now = np.concatenate([centres[:1], centres[0] + np.cumsum(factors[:, None] * steps, 0)])
        soon, back = _pairs(now, turns, times)
        top, evidence = prior @ np.ones(count), np.zeros((count, count))
        for a, b in soon if turn < len(REACH) // 2 else soon + back:
            found = None if _held(a, b) else _match(looks, turns, now, a, b, reach)
            if found is None:
                continue
            _, normal, off = found
            weight = _soft(off, reach)
            # The offset grows with b's lead: off = n . (p - c_b), and c_b - c_a = sum f_k d_k.
            lever = -normal @ steps[a:b].T
            wanted = lever @ factors[a:b] - off
            evidence[a:b, a:b] += (lever * weight[:, None]).T @ lever
            top[a:b] += (lever * weight[:, None]).T @ wanted
        raw = np.linalg.solve(prior + evidence, top)
        measured = _measured(evidence, lengths)
        # A stretch no LiDAR saw keeps the phone's length: its neighbours' error isn't its own.
        raw[~measured] = 1.0
        factors = np.clip(raw, LEAST, MOST)
    limit = float(lengths[raw != factors].sum() / max(lengths.sum(), 1e-9))
    return factors, measured, limit


def _cross(v: F64) -> F64:
    x, y, z = v
    return np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])


def _turned(by: F64) -> F64:
    angle = float(np.linalg.norm(by))
    if angle < 1e-12:
        return np.eye(3)
    k = _cross(by / angle)
    return np.asarray(np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * k @ k)


def _vector(rotation: F64) -> F64:
    """The turn of a small rotation, as `_turned` takes it."""
    return (
        np.array(
            [
                rotation[2, 1] - rotation[1, 2],
                rotation[0, 2] - rotation[2, 0],
                rotation[1, 0] - rotation[0, 1],
            ]
        )
        / 2
    )


def _settle(looks: Sequence[Look], turns: F64, path: F64, times: F64) -> tuple[F64, F64]:
    """Every camera's turn and centre, held to `path`, the phone's turning and gravity."""
    count = len(path)
    steps = np.diff(path, axis=0)
    sure = 1 / (STEP_M + STEP_SHARE * np.linalg.norm(steps, axis=1)) ** 2
    seconds = np.maximum(np.diff(times), 0.05)
    first = turns.copy()
    turns, centres = turns.copy(), path.copy()
    for reach in FINE:
        soon, back = _pairs(centres, turns, times)
        bottom, top = np.zeros((6 * count, 6 * count)), np.zeros(6 * count)
        for a, b in soon + back:
            found = None if _held(a, b) else _match(looks, turns, centres, a, b, reach)
            if found is None:
                continue
            p, normal, off = found
            weight = _soft(off, reach)
            rows = np.hstack(
                [
                    np.cross(p - centres[a], normal),
                    normal,
                    -np.cross(p - centres[b], normal),
                    -normal,
                ]
            )
            at = np.r_[6 * a : 6 * a + 6, 6 * b : 6 * b + 6]
            bottom[np.ix_(at, at)] += (rows * weight[:, None]).T @ rows
            top[at] -= (rows * weight[:, None]).T @ off
        for k in range(count - 1):
            i, j = 6 * k, 6 * k + 6
            # World turns: how far the pair's relative turn has left the phone's.
            drift = [turns[m].T @ first[m] for m in (k, k + 1)]
            wrong = _vector(drift[1]) - _vector(drift[0])
            stiff = 1 / (TURN_RAD**2 * seconds[k])
            for at, sign in ((i, -1.0), (j, 1.0)):
                top[at : at + 3] -= sign * stiff * wrong
                top[at + 3 : at + 6] -= sign * sure[k] * (centres[k + 1] - centres[k] - steps[k])
                for other, also in ((i, -1.0), (j, 1.0)):
                    d = np.arange(3)
                    bottom[at + d, other + d] += sign * also * stiff
                    bottom[at + 3 + d, other + 3 + d] += sign * also * sure[k]
        for k in range(count):
            tilt = _vector(turns[k].T @ first[k])
            for axis in (0, 2):  # y is up
                bottom[6 * k + axis, 6 * k + axis] += 1 / TILT_RAD**2
                top[6 * k + axis] -= tilt[axis] / TILT_RAD**2
        fixed = np.r_[1, 3, 4, 5]  # the first camera's heading and place
        bottom[fixed, fixed] += 1e9
        move = np.linalg.solve(bottom, top).reshape(count, 6)
        for k in range(count):
            turns[k] = turns[k] @ _turned(move[k, :3]).T
        centres = centres + move[:, 3:]
    return turns, centres


def _agree(
    looks: Sequence[Look], turns: F64, centres: F64, a: int, b: int
) -> tuple[float, float] | None:
    """Median distance of `a`'s points to `b`'s surfaces, and the share within 2 cm.

    A point in front of what `b` measured counts against it, however far: `b` saw through
    it, so a room standing in two places shows. A point well behind is only hidden."""
    one, two = looks[a], looks[b]
    here = one.good.ravel().nonzero()[0][::STEP]
    q = (one.points.reshape(-1, 3)[here] @ turns[a] + centres[a] - centres[b]) @ turns[b].T
    q = q[q[:, 2] > 0.1]
    u, v = np.floor(q[:, :2] / q[:, 2:] * two.focal + two.middle).astype(int).T
    height, width = two.good.shape
    on = (u >= 0) & (v >= 0) & (u < width) & (v < height)
    on[on] = two.good[v[on], u[on]]
    q, target, normal = q[on], two.points[v[on], u[on]], two.normals[v[on], u[on]]
    off = np.abs(((q - target) * normal).sum(1))
    seen = (off < 0.02) | (q[:, 2] < target[:, 2] + HIDDEN_M)
    if np.count_nonzero(seen) < MIN_POINTS:
        return None
    return float(np.median(off[seen])), float(np.mean(off[seen] < 0.02))


def _apart(looks: Sequence[Look], turns: F64, centres: F64, pairs: Pairs) -> dict[str, float]:
    """How far apart (m) the surfaces of `pairs` lie, and the share within 2 cm."""
    both = [_agree(looks, turns, centres, *way) for a, b in pairs for way in ((a, b), (b, a))]
    found = np.array([one for one in both if one is not None])
    if not len(found):
        return {"pairs": 0, "medianM": 0.0, "within2cm": 0.0}
    return {
        "pairs": len(found) // 2,
        "medianM": round(float(np.median(found[:, 0])), 4),
        "within2cm": round(float(np.mean(found[:, 1])), 3),
    }


def surfaces(looks: Sequence[Look], turns: F64, centres: F64) -> dict[str, float]:
    """How well the LiDAR surfaces of neighbouring and returning cameras lie on each other.

    A scan whose parts were solved apart shows here whatever its photos say, as long as they
    lie within sight of each other: parts further apart than `FAR_M` are never compared."""
    soon, back = _pairs(centres, turns, np.arange(len(looks), dtype=np.float64))
    return _apart(looks, turns, centres, [pair for pair in soon + back if _held(*pair)])


def find(
    records: Sequence[Mapping[str, Any]],
    lidar: Mapping[str, npt.NDArray[Any]],
    names: Sequence[str],
) -> tuple[Changes, dict[str, Any]]:
    """What `carry` needs to put right the `transform` of `records`, a frame log.

    `lidar[f"{name}.depth"]` and `.confidence` are the planes of the frame called `name`.
    The first frame that has LiDAR keeps its place and heading. No changes when the path is
    left alone; then the report's `reason` says why.
    """
    report: dict[str, Any] = {"corrected": False, "reason": None}
    seen = [
        i
        for i, (row, name) in enumerate(zip(records, names, strict=True))
        if f"{name}.depth" in lidar and row.get("trackingState", "normal") == "normal"
    ]
    if len(seen) < MIN_FRAMES:
        return [], {**report, "reason": "too few frames with LiDAR"}
    looks = [
        _look(records[i], lidar[f"{names[i]}.depth"], lidar[f"{names[i]}.confidence"]) for i in seen
    ]
    poses = [bundle.world_to_camera(bundle.matrix(records[i]["transform"], 4)) for i in seen]
    turns = np.array([r for r, _ in poses])
    centres = np.array([-r.T @ t for r, t in poses])
    times = np.array([float(records[i]["timestamp"]) for i in seen])
    factors, measured, limited = _stretch(looks, turns, centres, times)
    steps = np.diff(centres, axis=0)
    path = np.concatenate([centres[:1], centres[0] + np.cumsum(factors[:, None] * steps, 0)])
    new_turns, new_centres = _settle(looks, turns, path, times)
    # Judged on the same pairs, near on either path: one alone would hide its own misses.
    listed = [*_pairs(centres, turns, times), *_pairs(new_centres, new_turns, times)]
    check = sorted({pair for pairs in listed for pair in pairs if _held(*pair)})
    before = _apart(looks, turns, centres, check)
    after = _apart(looks, new_turns, new_centres, check)
    lengths = np.linalg.norm(steps, axis=1)
    total = max(float(lengths.sum()), 1e-9)
    part = np.minimum((np.cumsum(lengths) / total * 8).astype(int), 7)
    moved = np.linalg.norm(new_centres - centres, axis=1)
    report.update(
        frames=len(seen),
        measured=round(float(lengths[measured].sum()) / total, 3),
        factor=round(float((factors * lengths).sum() / total), 4),
        parts=[
            round(float(np.average(factors[part == k], weights=lengths[part == k] + 1e-9)), 3)
            for k in range(8)
            if (part == k).any()
        ],
        movedM={
            "median": round(float(np.median(moved)), 3),
            "most": round(float(np.percentile(moved, 90)), 3),
            "max": round(float(moved.max()), 3),
        },
        before=before,
        after=after,
    )
    if limited > LIMITED:
        return [], {**report, "reason": "the path is further out than a short path can be"}
    if report["measured"] < MEASURED:
        return [], {**report, "reason": "the LiDAR saw too little of the path"}
    if after["pairs"] < max(MIN_PAIRS, KEPT * before["pairs"]):
        return [], {**report, "reason": "too few pairs of frames see the same surfaces"}
    if after["medianM"] > BETTER * before["medianM"] or after["within2cm"] < before["within2cm"]:
        return [], {**report, "reason": "the phone's own path fits its LiDAR as well"}
    if report["movedM"]["most"] < LEAVE_M:
        return [], {**report, "reason": "the camera solve puts so little right by itself"}
    changes = []
    for k in range(len(seen)):
        turn = new_turns[k].T @ turns[k]
        changes.append((times[k], turn, new_centres[k] - turn @ centres[k]))
    return changes, {**report, "corrected": True}


def correct(
    records: Sequence[Mapping[str, Any]],
    lidar: Mapping[str, npt.NDArray[Any]],
    names: Sequence[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """`records` with their `transform` put right, or as they are, and `find`'s report."""
    changes, report = find(records, lidar, names)
    return carry(records, changes), report


def carry(records: Sequence[Mapping[str, Any]], changes: Changes) -> list[dict[str, Any]]:
    """`records` moved by `changes`, blended in between; as they are when there are none."""
    if not changes:
        return [dict(r) for r in records]
    times = np.array([t for t, _, _ in changes])
    out = []
    for record in records:
        now = float(record["timestamp"])
        k = int(np.clip(np.searchsorted(times, now) - 1, 0, len(times) - 2))
        share = float(np.clip((now - times[k]) / max(times[k + 1] - times[k], 1e-9), 0, 1))
        pose = bundle.matrix(record["transform"], 4)
        (_, one, here), (_, two, there) = changes[k], changes[k + 1]
        between = _turned(share * _vector(two @ one.T)) @ one
        # Where each change takes this camera, not the shifts: those swing with the turn.
        spot = (1 - share) * (one @ pose[:3, 3] + here) + share * (two @ pose[:3, 3] + there)
        pose = pose.copy()
        pose[:3, :3] = between @ pose[:3, :3]
        pose[:3, 3] = spot
        out.append({**record, "transform": pose.ravel().tolist()})
    return out
