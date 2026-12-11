"""Where the broom that is *not* a target grows, and the forbs among it: pure numpy, no bpy.

Broom does not stand on a grid. Its seed drops within a few metres of the parent (pods burst and
throw it), ants and runoff carry some further, and it takes hold where the ground was disturbed:
road verges, fence lines, drainages, and the edges of earlier clearing. So the infestation here is
a Thomas cluster process:

1. Parents (mature seed sources) are an inhomogeneous Poisson process whose intensity is a
   disturbance mask: distance to the ranch road and fence (proplayout), concave ground (the
   drainages, from the terrain's curvature), and the work swath's edge.
2. Each parent has a Poisson number of offspring, scattered round it with a Gaussian kernel of its
   own width (a thicket), and a few on a long tail, pulled downslope (ants, water).
3. Every plant gets an age, older near its parent: seedlings (10-40 cm) far outnumber mature
   shrubs (1.6-3 m), so a thicket is a tall dark core with satellites and seedlings around it.

Inside the swath only seedlings survive the filter: the robot pulls the year-2 regrowth (the
plan's targets, which stay exactly where the timeline put them), and the seedbank keeps
germinating, as it does for decades. Nothing tall stands between a low camera and the robot.

Seeded and deterministic; tested in tests/test_infestation.py.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

Height = Callable[[np.ndarray, np.ndarray], np.ndarray]

# Size classes: seedling, juvenile, mid, mature (metres tall).
CLASSES = ("seedling", "juvenile", "mid", "mature")
HEIGHTS = ((0.1, 0.4), (0.4, 0.9), (0.9, 1.6), (1.6, 3.0))
# Crown radius over height, per class (seedlings are a stem or two; old plants spread).
SPREAD = (0.35, 0.45, 0.5, 0.5)
# Age thresholds (see `_age`): below the first a seedling, and so on.
AGE_EDGES = (0.55, 1.05, 1.75)

ROAD_HALF = 1.8
SWATH_MARGIN = (
    1.2  # nothing but seedlings within this of the swath (the robot turns there)
)
ROW_CLEAR = 0.6  # seedlings stay this far off a row line (the robot walks it)
TARGET_CLEAR = 0.45


@dataclass
class Context:
    """What the placement reads from the world: all Blender x, y (metres)."""

    height: Height
    swath: dict
    rows: list[float] = field(default_factory=list)
    targets: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    road: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    fences: list[np.ndarray] = field(default_factory=list)
    keep_out: list[tuple[float, float, float]] = field(default_factory=list)  # x, y, r
    oaks: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    # Low cameras: (pos (3,), look (3,), horizontal half-angle in radians), from every frame.
    cameras: list[tuple[np.ndarray, np.ndarray, float]] = field(default_factory=list)
    region: tuple[float, float, float, float] = (-260.0, 230.0, -430.0, 230.0)
    # Stands known to be there (x, y): the old stand on the swath's edge the camera looks across.
    anchors: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))


@dataclass
class Plants:
    xy: np.ndarray  # (n, 2)
    cls: np.ndarray  # (n,) int, index into CLASSES
    height: np.ndarray  # (n,) metres
    parent: np.ndarray  # (n,) int, the cluster each plant came from (-1: none)
    yaw: np.ndarray

    def __len__(self) -> int:
        return len(self.xy)

    def take(self, m: np.ndarray) -> Plants:
        return Plants(
            self.xy[m], self.cls[m], self.height[m], self.parent[m], self.yaw[m]
        )


# ------------------------------------------------------------------ the disturbance mask


def _seg_distance(px: np.ndarray, py: np.ndarray, line: np.ndarray) -> np.ndarray:
    """Distance from points to a polyline (chunked over segments)."""
    d = np.full(px.shape, np.inf)
    if len(line) < 2:
        return d
    a = line[:-1]
    b = line[1:]
    for k in range(0, len(a), 256):
        ax, ay = a[k : k + 256, 0], a[k : k + 256, 1]
        bx, by = b[k : k + 256, 0], b[k : k + 256, 1]
        vx, vy = bx - ax, by - ay
        ll = np.maximum(vx * vx + vy * vy, 1e-12)
        t = ((px[:, None] - ax) * vx + (py[:, None] - ay) * vy) / ll
        t = np.clip(t, 0, 1)
        dx = px[:, None] - (ax + t * vx)
        dy = py[:, None] - (ay + t * vy)
        d = np.minimum(d, np.sqrt(dx * dx + dy * dy).min(axis=1))
    return d


def swath_distance(sw: dict, x, y) -> np.ndarray:
    """Distance to the swath rectangle (0 inside)."""
    ox = np.maximum(np.maximum(sw["x0"] - x, x - sw["x1"]), 0)
    oy = np.maximum(np.maximum(sw["y0"] - y, y - sw["y1"]), 0)
    return np.hypot(ox, oy)


def in_swath(sw: dict, x, y, margin: float = 0.0) -> np.ndarray:
    return (
        (x > sw["x0"] - margin)
        & (x < sw["x1"] + margin)
        & (y > sw["y0"] - margin)
        & (y < sw["y1"] + margin)
    )


def concavity(height: Height, x, y, e: float = 5.0) -> np.ndarray:
    """Mean of the four neighbours e metres away minus the centre: > 0 in draws and swales."""
    h = height(x, y)
    ring = (
        height(x + e, y) + height(x - e, y) + height(x, y + e) + height(x, y - e)
    ) / 4
    return np.asarray(ring - h, dtype=np.float64)


def _patchy(x, y) -> np.ndarray:
    """A smooth deterministic field in [0, 1], 40-120 m features: some ground escaped the broom."""
    v = (
        0.5 * np.sin(x / 53.0 + 0.4) * np.sin(y / 41.0 + 1.9)
        + 0.3 * np.sin(x / 23.0 + y / 29.0 - 0.8)
        + 0.2 * np.sin(-x / 17.0 + y / 13.0 + 2.6)
    )
    return 0.5 + 0.5 * v


def disturbance(ctx: Context, x, y) -> np.ndarray:
    """Relative parent intensity in [0, ~1]: roads, fences, drainages and the swath's edge."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    w = np.full(x.shape, 0.12)
    if len(ctx.road) >= 2:
        d = np.maximum(_seg_distance(x, y, ctx.road) - ROAD_HALF, 0)
        w += 0.9 * np.exp(-d / 7.0)
    for f in ctx.fences:
        w += 0.6 * np.exp(-_seg_distance(x, y, f) / 5.0)
    lap = concavity(ctx.height, x, y)
    w += 0.7 * np.clip(lap / 0.35, 0, 1)
    if ctx.swath:
        d = swath_distance(ctx.swath, x, y)
        # The swath was chosen because it is infested: its edges are the oldest stand.
        w += 0.8 * np.exp(-d / 14.0) * (d > 0) + 0.3 * (d == 0)
    return np.minimum(w, 1.6) * (0.25 + 0.75 * _patchy(x, y))


# ------------------------------------------------------------------ the cluster process


def thomas(
    ctx: Context,
    rng: np.random.Generator,
    stands_per_ha: float = 7.0,
    offspring: float = 30.0,
) -> Plants:
    """The raw process, two levels deep: stands (old infestations, by thinning against
    `disturbance`), mature parents round each stand (kept where the ground suits them, so a
    stand by a road or fence strings out along it), then each parent's offspring."""
    x0, x1, y0, y1 = ctx.region
    area_ha = (x1 - x0) * (y1 - y0) / 1e4
    n = rng.poisson(stands_per_ha * area_ha)
    sx = rng.uniform(x0, x1, n)
    sy = rng.uniform(y0, y1, n)
    ws = disturbance(ctx, sx, sy)
    keep = rng.random(n) < ws
    sx, sy, ws = sx[keep], sy[keep], ws[keep]
    if len(ctx.anchors):
        sx = np.concatenate([ctx.anchors[:, 0], sx])
        sy = np.concatenate([ctx.anchors[:, 1], sy])
        ws = np.concatenate([np.ones(len(ctx.anchors)), ws])
    # Anchors are old, dense thickets: more parents, packed closer.
    anchor = np.arange(len(sx)) < len(ctx.anchors)
    k = rng.poisson(4.0, len(sx)) + 1 + 9 * anchor
    src = np.repeat(np.arange(len(sx)), k)
    spread = np.where(anchor, 4.5, 11.0)[src]
    px = sx[src] + rng.normal(0, 1.0, len(src)) * spread
    py = sy[src] + rng.normal(0, 1.0, len(src)) * spread
    wp = disturbance(ctx, px, py)
    keep = (rng.random(len(src)) < wp / ws[src]) | (rng.random(len(src)) < 0.25)
    keep[np.unique(src, return_index=True)[1]] = True  # every stand has its founder
    px, py = px[keep], py[keep]
    m = len(px)
    # Each parent: its own thicket width and vigour (a few big old stands, many small ones).
    sigma = rng.uniform(1.8, 6.5, m)
    vigour = rng.lognormal(0.0, 0.6, m)
    counts = rng.poisson(offspring * vigour)
    # Downslope, for the long tail (water carries seed down the draws).
    e = 3.0
    gx = (ctx.height(px + e, py) - ctx.height(px - e, py)) / (2 * e)
    gy = (ctx.height(px, py + e) - ctx.height(px, py - e)) / (2 * e)
    g = np.hypot(gx, gy) + 1e-9
    down = np.stack([-gx / g, -gy / g], axis=1)

    xs, ps, ages = [px], [np.arange(m)], [rng.uniform(2.2, 3.4, m)]
    for i in range(m):
        k = counts[i]
        if not k:
            continue
        off = rng.normal(0, sigma[i], (k, 2))
        r = np.hypot(off[:, 0], off[:, 1]) / sigma[i]
        far = rng.random(k) < 0.1
        if far.any():
            # Ants and runoff: an exponential tail, biased down the slope.
            nf = int(far.sum())
            dist = rng.exponential(4.0 * sigma[i], nf)
            ang = rng.uniform(0, 2 * math.pi, nf)
            dirs = np.stack([np.cos(ang), np.sin(ang)], axis=1) + 0.8 * down[i]
            dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
            off[far] = dirs * dist[:, None]
            r[far] = dist / sigma[i]
        xs.append(np.stack([px[i] + off[:, 0], py[i] + off[:, 1]], axis=1))
        ps.append(np.full(k, i))
        ages.append(_age(rng, r))
    xy = np.concatenate([np.stack([px, py], axis=1), *xs[1:]])
    parent = np.concatenate(ps)
    age = np.concatenate(ages)
    cls = np.digitize(age, AGE_EDGES)
    lo = np.array([h[0] for h in HEIGHTS])[cls]
    hi = np.array([h[1] for h in HEIGHTS])[cls]
    height = lo + (hi - lo) * rng.random(len(cls)) ** 1.3
    yaw = rng.uniform(0, 2 * math.pi, len(cls))
    return Plants(xy, cls.astype(np.int32), height, parent, yaw)


def _age(rng: np.random.Generator, r: np.ndarray) -> np.ndarray:
    """Older near the parent (they germinated first), young on the fringe; skewed young."""
    core = np.exp(-0.5 * r * r)
    return rng.exponential(0.5, len(r)) * (0.5 + 2.3 * core)


# ------------------------------------------------------------------ filters


def crown(p: Plants) -> np.ndarray:
    return p.height * np.array(SPREAD)[p.cls]


def _camera_block(ctx: Context, xy: np.ndarray, height: np.ndarray) -> np.ndarray:
    """True where a plant would stand in front of a low camera or hide the robot from it."""
    bad = np.zeros(len(xy), dtype=bool)
    if not ctx.cameras or not len(xy):
        return bad
    z = ctx.height(xy[:, 0], xy[:, 1])
    rad = 0.5 * height
    for pos, look, half in ctx.cameras:
        v = xy - pos[:2]
        d = np.hypot(v[:, 0], v[:, 1])
        near = d < 14.0
        if not near.any():
            continue
        f = look[:2] - pos[:2]
        fl = max(float(np.hypot(*f)), 1e-6)
        f = f / fl
        cosang = (v @ f) / np.maximum(d, 1e-6)
        ahead = cosang > math.cos(half + math.radians(10))
        # On the lens: anything over ankle height within 7 m, in view.
        bad |= near & ahead & (d < 7.0) & (height > 0.3)
        # Round the camera itself (shadows and the edge of frame): 1.5 m clear.
        bad |= d < 1.5 + rad
        # The sight line to the robot: clear by the crown plus 0.5 m where the plant reaches it.
        t = np.clip((v @ f) / fl, 0, 1)
        perp = np.hypot(v[:, 0] - t * f[0] * fl, v[:, 1] - t * f[1] * fl)
        line_z = pos[2] + t * (look[2] - pos[2])
        bad |= near & (perp < rad + 0.5) & (z + height > line_z - 0.4)
    return bad


def place(ctx: Context, seed: int = 4242, **kw) -> Plants:
    """The infestation's non-target broom, filtered for the work and the cameras."""
    rng = np.random.default_rng(seed)
    p = thomas(ctx, rng, **kw)
    if len(ctx.targets):
        p = _concat(p, seedbank(ctx.targets, rng))
    x0, x1, y0, y1 = ctx.region
    x, y = p.xy[:, 0], p.xy[:, 1]
    ok = (x > x0) & (x < x1) & (y > y0) & (y < y1)
    sw = ctx.swath
    if sw:
        inside = in_swath(sw, x, y, SWATH_MARGIN)
        # The swath keeps only its seedbank: first-year seedlings, off the row lines and targets.
        ok &= ~inside | (p.cls == 0)
        ok &= ~inside | (p.height < 0.3)
        if ctx.rows:
            rows = np.asarray(ctx.rows)
            dr = np.abs(y[:, None] - rows[None, :]).min(axis=1)
            ok &= ~inside | (dr > ROW_CLEAR)
        if len(ctx.targets):
            dt = _point_distance(p.xy, ctx.targets)
            ok &= dt > TARGET_CLEAR
    cr = crown(p)
    if len(ctx.road) >= 2:
        ok &= _seg_distance(x, y, ctx.road) > ROAD_HALF + 0.2 + 0.6 * cr
    for fx, fy, r in ctx.keep_out:
        ok &= np.hypot(x - fx, y - fy) > r + cr
    if len(ctx.oaks):
        ok &= _point_distance(p.xy, ctx.oaks) > 1.0 + cr
    ok &= ~_camera_block(ctx, p.xy, p.height)
    p = p.take(ok)
    return thin(p)


def seedbank(targets: np.ndarray, rng: np.random.Generator, per: float = 1.4) -> Plants:
    """First-year seedlings round each target: last year's plants dropped their seed there."""
    k = rng.poisson(per, len(targets))
    src = np.repeat(np.arange(len(targets)), k)
    xy = targets[src] + rng.normal(0, 1.3, (len(src), 2))
    h = 0.1 + 0.18 * rng.random(len(src)) ** 1.5
    return Plants(
        xy,
        np.zeros(len(src), dtype=np.int32),
        h,
        np.full(len(src), -1),
        rng.uniform(0, 2 * math.pi, len(src)),
    )


def _concat(a: Plants, b: Plants) -> Plants:
    return Plants(
        np.concatenate([a.xy, b.xy]),
        np.concatenate([a.cls, b.cls]).astype(np.int32),
        np.concatenate([a.height, b.height]),
        np.concatenate([a.parent, b.parent]),
        np.concatenate([a.yaw, b.yaw]),
    )


def _point_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    out = np.full(len(a), np.inf)
    for k in range(0, len(b), 2048):
        bb = b[k : k + 2048]
        d = np.hypot(a[:, 0, None] - bb[None, :, 0], a[:, 1, None] - bb[None, :, 1])
        out = np.minimum(out, d.min(axis=1))
    return out


def thin(p: Plants) -> Plants:
    """Biggest first: a plant may not stand inside a bigger one's core. Seedlings tuck in closer."""
    order = np.argsort(-p.height, kind="stable")
    cr = crown(p)
    cell = 2.0
    grid: dict[tuple[int, int], list[int]] = {}
    keep = []
    for i in order:
        x, y = p.xy[i]
        gi, gj = math.floor(x / cell), math.floor(y / cell)
        reach = math.ceil((cr[i] + 1.6) / cell)
        ok = True
        for a in range(gi - reach, gi + reach + 1):
            for b in range(gj - reach, gj + reach + 1):
                for j in grid.get((a, b), ()):
                    d = math.hypot(x - p.xy[j, 0], y - p.xy[j, 1])
                    # Thickets interlock: crowns may overlap, cores may not.
                    need = 0.4 * (cr[i] + cr[j]) if p.cls[i] else 0.6 * cr[j] + 0.08
                    if d < need:
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            keep.append(i)
            grid.setdefault((gi, gj), []).append(i)
    m = np.zeros(len(p), dtype=bool)
    m[keep] = True
    return p.take(m)


# ------------------------------------------------------------------ forbs among the grass

FORBS = ("tarweed", "mustard", "thistle")
FORB_HEIGHTS = ((0.25, 0.6), (0.7, 1.5), (0.35, 0.9))


def forbs(ctx: Context, centre: np.ndarray, radius: float, seed: int = 99) -> Plants:
    """Native tarweed in loose drifts, dry mustard on disturbed ground, a few thistles.

    Clustered too (each a Thomas process of its own), within `radius` of `centre`; off the row
    lines and clear of the cameras the same way as the broom. `cls` indexes FORBS."""
    rng = np.random.default_rng(seed)
    out = []
    for k, (n_par, per, sig) in enumerate(((45, 20, 3.5), (70, 9, 2.0), (30, 5, 1.2))):
        ang = rng.uniform(0, 2 * math.pi, n_par)
        rr = radius * np.sqrt(rng.random(n_par))
        par = centre + np.stack([np.cos(ang), np.sin(ang)], axis=1) * rr[:, None]
        if k == 1:
            # Mustard wants disturbance: thin its parents by the mask.
            par = par[rng.random(n_par) * 1.6 < disturbance(ctx, par[:, 0], par[:, 1])]
        for c in par:
            m = rng.poisson(per)
            out.append((c + rng.normal(0, sig, (m, 2)), np.full(m, k)))
    xy = np.concatenate([o[0] for o in out])
    cls = np.concatenate([o[1] for o in out]).astype(np.int32)
    lo = np.array([h[0] for h in FORB_HEIGHTS])[cls]
    hi = np.array([h[1] for h in FORB_HEIGHTS])[cls]
    height = lo + (hi - lo) * rng.random(len(cls))
    p = Plants(
        xy, cls, height, np.full(len(cls), -1), rng.uniform(0, 2 * math.pi, len(cls))
    )
    x, y = xy[:, 0], xy[:, 1]
    ok = np.ones(len(p), dtype=bool)
    if ctx.swath and ctx.rows:
        inside = in_swath(ctx.swath, x, y, SWATH_MARGIN)
        dr = np.abs(y[:, None] - np.asarray(ctx.rows)[None, :]).min(axis=1)
        ok &= ~inside | (dr > 0.75)
    if len(ctx.targets):
        ok &= _point_distance(xy, ctx.targets) > 0.5
    if len(ctx.road) >= 2:
        ok &= _seg_distance(x, y, ctx.road) > ROAD_HALF + 0.3
    for fx, fy, r in ctx.keep_out:
        ok &= np.hypot(x - fx, y - fy) > r
    ok &= ~_camera_block(ctx, xy, height)
    return p.take(ok)


# ------------------------------------------------------------------ statistics (for the tests)


def nn_ratio(xy: np.ndarray, area: float) -> float:
    """Clark-Evans ratio: mean nearest-neighbour distance over CSR's 0.5/sqrt(density).

    1 is complete spatial randomness, < 1 clustered, > 1 regular (a jittered grid is ~1.3+)."""
    d = np.full(len(xy), np.inf)
    for k in range(0, len(xy), 1024):
        b = xy[k : k + 1024]
        dd = np.hypot(xy[:, 0, None] - b[None, :, 0], xy[:, 1, None] - b[None, :, 1])
        idx = np.arange(k, k + len(b))
        dd[idx, np.arange(len(b))] = np.inf
        d = np.minimum(d, dd.min(axis=1))
    return float(d.mean() / (0.5 / math.sqrt(len(xy) / area)))


def ripley_l(xy: np.ndarray, area: float, r: float) -> float:
    """Besag's L(r) = sqrt(K(r)/pi) (no edge correction): equals r under CSR, above it when clustered."""
    n = len(xy)
    cnt = 0
    for k in range(0, n, 1024):
        b = xy[k : k + 1024]
        dd = np.hypot(xy[:, 0, None] - b[None, :, 0], xy[:, 1, None] - b[None, :, 1])
        cnt += int((dd < r).sum()) - len(b)
    k_r = area * cnt / (n * (n - 1))
    return math.sqrt(k_r / math.pi)
