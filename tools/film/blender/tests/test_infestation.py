"""The broom infestation's spatial process: clustered, skewed young, disturbance-led, deterministic."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np

# world/__init__.py imports bpy; infestation.py itself is pure numpy, so load it on its own.
_spec = importlib.util.spec_from_file_location(
    "infestation", Path(__file__).resolve().parents[1] / "world" / "infestation.py"
)
assert _spec and _spec.loader
inf = importlib.util.module_from_spec(_spec)
sys.modules["infestation"] = inf  # dataclasses look their module up
_spec.loader.exec_module(inf)

SWATH = {"x0": -60.0, "x1": 60.0, "y0": -54.0, "y1": 54.0}
ROWS = [-52.65 + 2.7 * k for k in range(40)]
REGION = (-200.0, 200.0, -200.0, 200.0)


def hill(x, y):
    """A slope with a north-south draw down its middle."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    return 0.1 * y + 3.0 * (1 - np.exp(-((x - 120) ** 2) / (2 * 15.0**2))) * -1


def ctx(**kw) -> inf.Context:
    road = np.stack([np.full(400, 110.0), np.linspace(-200, 200, 400)], axis=1)
    fence = np.array([[-200.0, -92.0], [200.0, -92.0]])
    base = {
        "height": hill,
        "swath": SWATH,
        "rows": ROWS,
        "road": road,
        "fences": [fence],
        "region": REGION,
    }
    base.update(kw)
    return inf.Context(**base)


def area() -> float:
    x0, x1, y0, y1 = REGION
    return (x1 - x0) * (y1 - y0)


def test_clustered_well_above_random():
    p = inf.place(ctx(), seed=1)
    assert len(p) > 300
    outside = ~inf.in_swath(SWATH, p.xy[:, 0], p.xy[:, 1], inf.SWATH_MARGIN)
    xy = p.xy[outside]
    a = area() - (120 + 2 * inf.SWATH_MARGIN) * (108 + 2 * inf.SWATH_MARGIN)
    # Clark-Evans: complete spatial randomness is 1, a jittered grid well above 1.
    assert inf.nn_ratio(xy, a) < 0.6
    # Ripley's L at thicket scale is far above r (CSR gives L(r) = r).
    assert inf.ripley_l(xy, a, 5.0) > 2.5 * 5.0


def test_csr_and_grid_reference_values():
    """The statistics themselves: CSR near 1, a jittered grid regular (> 1)."""
    rng = np.random.default_rng(3)
    csr = rng.uniform(-200, 200, (3000, 2))
    assert 0.9 < inf.nn_ratio(csr, area()) < 1.1
    assert abs(inf.ripley_l(csr, area(), 5.0) - 5.0) < 0.8
    g = np.stack(np.meshgrid(np.arange(-195, 200, 7.0), np.arange(-195, 200, 7.0)), -1)
    grid = g.reshape(-1, 2) + rng.uniform(-1, 1, (g.size // 2, 2))
    assert inf.nn_ratio(grid, area()) > 1.4


def test_sizes_skew_to_seedlings():
    p = inf.place(ctx(), seed=2)
    counts = np.bincount(p.cls, minlength=4)
    assert counts[0] > counts[1] > counts[3]
    assert counts[0] / len(p) > 0.4
    assert counts[3] > 15  # there are mature seed sources to make thickets of
    assert (p.height >= 0.1).all() and (p.height <= 3.0).all()
    lo = np.array([h[0] for h in inf.HEIGHTS])[p.cls]
    hi = np.array([h[1] for h in inf.HEIGHTS])[p.cls]
    assert ((p.height >= lo) & (p.height <= hi)).all()


def test_older_plants_near_their_parent():
    rng = np.random.default_rng(5)
    r = np.concatenate([np.zeros(4000), np.full(4000, 2.5)])
    age = inf._age(rng, r)
    assert age[:4000].mean() > 1.8 * age[4000:].mean()


def test_deterministic():
    a = inf.place(ctx(), seed=7)
    b = inf.place(ctx(), seed=7)
    assert np.array_equal(a.xy, b.xy) and np.array_equal(a.height, b.height)
    c = inf.place(ctx(), seed=8)
    assert len(c) != len(a) or not np.array_equal(a.xy, c.xy)


def test_follows_the_disturbance():
    """Denser by the road and fence than out in the open grass, same patchiness."""
    p = inf.place(ctx(), seed=4)
    x, y = p.xy[:, 0], p.xy[:, 1]
    near_road = (np.abs(x - 110) > 2.5) & (np.abs(x - 110) < 12) & (np.abs(y) < 150)
    open_ = (np.abs(x + 140) < 9.5) & (np.abs(y) < 150) & (np.abs(y + 92) > 20)
    assert near_road.sum() > 2 * max(open_.sum(), 1)
    w = inf.disturbance(ctx(), np.array([110 + 4.0, -150.0]), np.array([0.0, 0.0]))
    assert w[0] > w[1]


def test_swath_keeps_only_seedlings_off_the_rows_and_targets():
    rng = np.random.default_rng(1)
    targets = np.stack([rng.uniform(-58, 58, 200), rng.uniform(-52, 52, 200)], axis=1)
    p = inf.place(ctx(targets=targets), seed=6)
    inside = inf.in_swath(SWATH, p.xy[:, 0], p.xy[:, 1], inf.SWATH_MARGIN)
    assert inside.sum() > 20
    assert (p.cls[inside] == 0).all() and (p.height[inside] < 0.3).all()
    dr = np.abs(p.xy[inside, 1][:, None] - np.array(ROWS)[None, :]).min(axis=1)
    assert dr.min() > inf.ROW_CLEAR
    dt = np.hypot(
        p.xy[:, 0, None] - targets[None, :, 0], p.xy[:, 1, None] - targets[None, :, 1]
    )
    assert dt.min() > inf.TARGET_CLEAR


def test_nothing_tall_between_a_low_camera_and_the_robot():
    cam = (np.array([-56.0, -57.0, 1.2]), np.array([-54.0, -53.0, 0.4]), 0.45)
    p = inf.place(ctx(cameras=[cam], region=(-120, 0, -120, 0)), seed=9)
    v = p.xy - cam[0][:2]
    d = np.hypot(v[:, 0], v[:, 1])
    f = (cam[1][:2] - cam[0][:2]) / np.hypot(*(cam[1][:2] - cam[0][:2]))
    ahead = (v @ f) / np.maximum(d, 1e-6) > math.cos(cam[2] + math.radians(10))
    assert not (ahead & (d < 7) & (p.height > 0.3)).any()
    assert (d > 1.5).all()


def test_no_broom_on_the_road():
    p = inf.place(ctx(), seed=10)
    assert (np.abs(p.xy[:, 0] - 110) > inf.ROAD_HALF).all()


def test_forbs_clustered_and_off_the_rows():
    c = ctx()
    f = inf.forbs(c, np.array([0.0, -40.0]), 90.0, seed=3)
    assert len(f) > 300
    assert set(np.unique(f.cls)) <= {0, 1, 2}
    inside = inf.in_swath(SWATH, f.xy[:, 0], f.xy[:, 1], inf.SWATH_MARGIN)
    dr = np.abs(f.xy[inside, 1][:, None] - np.array(ROWS)[None, :]).min(axis=1)
    assert dr.min() > 0.75
    assert inf.nn_ratio(f.xy, math.pi * 90.0**2) < 0.7
