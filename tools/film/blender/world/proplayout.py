"""Where the ranch scale cues go: pure numpy, no bpy, so it is testable and terrain-agnostic.

Everything is placed relative to world.json's swath rectangle and follows whatever heightfield
`height(x, y)` describes, so the props move with the terrain if the terrain changes:

- a fire road traced across the slope with a grade limit (it winds where the hill is steep),
  passing about 50 m east of the swath;
- a property-line fence south of the swath, down off the east slope and round a corner post,
  with a ranch gate where it crosses the road;
- a stock trough beside the road and a white pickup parked on it 60-100 m from the swath.

The chase camera looks north from the swath's south-west corner, the overview pulls back south
over the west half: nothing here sits in front of the chase or in the overview's flight corridor.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

Height = Callable[[np.ndarray, np.ndarray], np.ndarray]

ROAD_HALF = 1.8  # a 3.6 m two-track
ROAD_STEP = 2.0  # grid cell is twice this
ROAD_MAX_GRADE = 0.12
SWATH_CLEAR = 30.0  # nothing closer than this to the swath (the robot never leaves it)
FENCE_SPACING = 3.5
GATE_WIDTH = 4.9  # a 16 ft tube gate
PICKUP_RANGE = (60.0, 100.0)


@dataclass
class Layout:
    road: np.ndarray  # (n, 2) centreline, 1 m apart
    fences: list[np.ndarray] = field(default_factory=list)  # polylines (n, 2)
    posts: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    corner_posts: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    gate: dict = field(default_factory=dict)  # pos (2,), yaw (rad, along the fence)
    trough: dict = field(default_factory=dict)  # pos, yaw
    pickup: dict = field(default_factory=dict)  # pos, yaw (rad, nose direction)


def swath_distance(sw: dict, x, y) -> np.ndarray:
    """Distance from points to the swath rectangle (0 inside)."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    ox = np.maximum(np.maximum(sw["x0"] - x, x - sw["x1"]), 0)
    oy = np.maximum(np.maximum(sw["y0"] - y, y - sw["y1"]), 0)
    return np.hypot(ox, oy)


def _meander(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """A smooth, deterministic field in [0, 1]: lets the road wander instead of running dead straight."""
    v = (
        0.5 * np.sin(x / 47.0 + 1.3) * np.sin(y / 61.0 - 0.7)
        + 0.3 * np.sin(x / 19.0 - y / 23.0 + 2.2)
        + 0.2 * np.sin(x / 11.0 + y / 13.0)
    )
    return 0.5 + 0.5 * v


def trace_road(
    height: Height,
    sw: dict,
    waypoints: list[tuple[float, float]],
    oaks: np.ndarray,
    cell: float = ROAD_STEP * 2,
    max_grade: float = ROAD_MAX_GRADE,
) -> np.ndarray:
    """The cheapest path through the waypoints on a 16-connected grid: length, plus a steep price
    for grade above `max_grade` (so it traverses the slope where going straight is too steep, the
    way ranch roads wind), plus keep-outs round the swath and oak trunks. Returns the centreline
    smoothed into arcs and resampled every metre."""

    wp = np.asarray(waypoints, dtype=np.float64)
    pad = 120.0
    gx = np.arange(wp[:, 0].min() - pad, wp[:, 0].max() + pad + cell, cell)
    gy = np.arange(wp[:, 1].min() - pad, wp[:, 1].max() + pad + cell, cell)
    X, Y = np.meshgrid(gx, gy)
    H = np.asarray(height(X.ravel(), Y.ravel()), dtype=np.float64).reshape(X.shape)
    # Per-node penalty (per metre travelled through it).
    # In swath-relative coordinates, so the road moves with the work, not with the world origin.
    pen = 0.35 * _meander(
        X - 0.5 * (sw["x0"] + sw["x1"]), Y - 0.5 * (sw["y0"] + sw["y1"])
    )
    d_sw = swath_distance(sw, X, Y)
    pen = (
        pen
        + np.where(d_sw < SWATH_CLEAR, 1e3, 0)
        + 4 * np.maximum(SWATH_CLEAR + 15 - d_sw, 0) / 15
    )
    if len(oaks):
        for ox, oy in oaks:
            d = np.hypot(X - ox, Y - oy)
            pen = pen + 6 * np.maximum(7 - d, 0) / 7
    ny, nx = X.shape
    moves = [
        (dj, di)
        for dj in (-2, -1, 0, 1, 2)
        for di in (-2, -1, 0, 1, 2)
        if (dj, di) != (0, 0) and math.gcd(abs(dj), abs(di)) == 1
    ]

    def node(p):
        return (
            int(np.clip(round((p[1] - gy[0]) / cell), 0, ny - 1)),
            int(np.clip(round((p[0] - gx[0]) / cell), 0, nx - 1)),
        )

    def search(a, b):
        dist = {a: 0.0}
        prev: dict = {}
        heap = [(0.0, a)]
        while heap:
            c, u = heapq.heappop(heap)
            if u == b:
                break
            if c > dist.get(u, math.inf):
                continue
            j, i = u
            for dj, di in moves:
                v = (j + dj, i + di)
                if not (0 <= v[0] < ny and 0 <= v[1] < nx):
                    continue
                run = cell * math.hypot(dj, di)
                grade = abs(H[v] - H[u]) / run
                w = run * (1 + 0.5 * (pen[u] + pen[v]))
                w += run * 60 * max(grade - max_grade, 0) / max_grade
                nc = c + w
                if nc < dist.get(v, math.inf):
                    dist[v] = nc
                    prev[v] = u
                    heapq.heappush(heap, (nc, v))
        path = [b]
        while path[-1] != a:
            path.append(prev[path[-1]])
        return path[::-1]

    nodes: list = []
    for a, b in itertools.pairwise(wp):
        seg = search(node(a), node(b))
        nodes.extend(seg if not nodes else seg[1:])
    line = np.array([[gx[i], gy[j]] for j, i in nodes])
    line = resample(line, 2.0)
    # Grid paths are kinked: relax into gentle arcs (ends fixed), then resample at 1 m.
    for _ in range(200):
        line[1:-1] = 0.25 * line[:-2] + 0.5 * line[1:-1] + 0.25 * line[2:]
    return resample(line, 1.0)


def resample(line: np.ndarray, spacing: float) -> np.ndarray:
    seg = np.hypot(*np.diff(line, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.arange(0.0, s[-1], spacing)
    return np.stack([np.interp(t, s, line[:, 0]), np.interp(t, s, line[:, 1])], axis=1)


def tangent_yaw(line: np.ndarray, i: int) -> float:
    a = line[max(i - 3, 0)]
    b = line[min(i + 3, len(line) - 1)]
    return math.atan2(b[1] - a[1], b[0] - a[0])


def posts_along(
    line: np.ndarray, spacing: float, rng: np.random.Generator
) -> np.ndarray:
    """Fence posts along a polyline, uneven as hand-set posts are (a regular comb of posts and their
    long golden-hour shadows read as a ladder from the air)."""
    dense = resample(line, 0.25)
    seg = np.hypot(*np.diff(dense, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    t = np.arange(0.0, s[-1] + 1e-6, spacing)
    t = np.clip(t + rng.uniform(-0.45, 0.45, len(t)) * (t > 0), 0, s[-1])
    return np.stack(
        [np.interp(t, s, dense[:, 0]), np.interp(t, s, dense[:, 1])], axis=1
    )


def _clear_of(points: np.ndarray, others: np.ndarray, r: float) -> np.ndarray:
    if not len(others) or not len(points):
        return np.ones(len(points), dtype=bool)
    d = np.hypot(
        points[:, 0, None] - others[None, :, 0], points[:, 1, None] - others[None, :, 1]
    )
    return d.min(axis=1) > r


def layout(height: Height, sw: dict, oaks: np.ndarray | None = None) -> Layout:
    """The whole set, from the swath rectangle and the heightfield."""
    oaks = (
        np.zeros((0, 2)) if oaks is None else np.asarray(oaks, dtype=np.float64)[:, :2]
    )
    x0, x1, y0, y1 = sw["x0"], sw["x1"], sw["y0"], sw["y1"]
    ym = 0.5 * (y0 + y1)
    rng = np.random.default_rng(2026)

    # The road comes up the valley from the south-east, passes the work about 50 m off its east
    # edge and climbs on north.
    road = trace_road(
        height,
        sw,
        [
            (x1 + 85, y0 - 380),
            (x1 + 44, y0 - 110),
            (x1 + 50, y0 + 20),
            (x1 + 70, y1 + 170),
        ],
        oaks,
    )
    d_sw = swath_distance(sw, road[:, 0], road[:, 1])

    # Property line: east-west, 38 m south of the swath, from the east slope down across the
    # road to a corner post, where the next line runs straight south, away from the work.
    yf = y0 - 38
    xc = x0 + 45
    east = np.array([[x1 + 170, yf], [xc, yf]])
    south = np.array([[xc, yf], [xc, y0 - 360]])
    fences = [east, south]

    # Gate where the road crosses the fence line.
    cross = np.nonzero(np.diff(np.sign(road[:, 1] - yf)))[0]
    gate: dict = {}
    if len(cross):
        i = int(cross[0])
        gate = {"pos": road[i].copy(), "yaw": 0.0, "road_yaw": tangent_yaw(road, i)}

    posts = np.concatenate([posts_along(f, FENCE_SPACING, rng) for f in fences])
    corners = np.array([east[0], [xc, yf], south[1]])
    if gate:
        g = gate["pos"]
        keep = np.hypot(posts[:, 0] - g[0], posts[:, 1] - g[1]) > GATE_WIDTH / 2 + 0.6
        posts = posts[keep]
        hinge = np.array(
            [[g[0] - GATE_WIDTH / 2 - 0.15, yf], [g[0] + GATE_WIDTH / 2 + 0.15, yf]]
        )
        corners = np.concatenate([corners, hinge])
    # No post on the road itself.
    on_road = ~_clear_of(posts, road, ROAD_HALF + 0.4)
    posts = posts[~on_road]
    posts = posts[_clear_of(posts, corners, 1.0)]

    # Pickup: on the road 60-100 m from the swath, beside the work, clear of oaks.
    lo, hi = PICKUP_RANGE
    ok = (d_sw > lo - 2) & (d_sw < hi - 10) & _clear_of(road, oaks, 9.0)
    if gate:
        ok &= _clear_of(road, gate["pos"][None, :], 25.0)
    h = np.asarray(height(road[:, 0], road[:, 1]), dtype=np.float64)
    slope = np.abs(np.gradient(h)) / 1.0  # road points are 1 m apart
    # Beside the work, on a flat stretch (a truck parks where it is level).
    score = np.abs(road[:, 1] - (ym + 10)) + 200 * slope + np.where(ok, 0, 1e6)
    i = int(np.argmin(score))
    yaw = tangent_yaw(road, i)
    # Pulled over to the right-hand verge, nose up the road (north).
    if math.cos(yaw - math.pi / 2) < 0:
        yaw += math.pi
    right = np.array([math.sin(yaw), -math.cos(yaw)])
    pickup = {"pos": road[i] + 0.9 * right, "yaw": yaw}

    # Trough: on the swath side of the road, south of the pickup, in the open.
    cands = []
    for j in range(len(road)):
        if not (SWATH_CLEAR + 12 < d_sw[j] < 70) or road[j, 1] > pickup["pos"][1] - 25:
            continue
        if road[j, 1] < yf + 8:
            continue
        cands.append(j)
    trough: dict = {}
    for j in sorted(cands, key=lambda j: abs(road[j, 1] - (pickup["pos"][1] - 35))):
        ty = tangent_yaw(road, j)
        n = np.array([-math.sin(ty), math.cos(ty)])
        if np.dot(n, np.array([0.5 * (x0 + x1), ym]) - road[j]) < 0:
            n = -n
        pos = road[j] + 7.5 * n
        if (
            swath_distance(sw, pos[0], pos[1]) > SWATH_CLEAR
            and _clear_of(pos[None], oaks, 8.0)[0]
        ):
            trough = {"pos": pos, "yaw": ty}
            break
    return Layout(road, fences, posts, corners, gate, trough, pickup)
