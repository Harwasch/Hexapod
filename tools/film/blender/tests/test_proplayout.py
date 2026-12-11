"""The ranch props' layout: clear of the swath, on the terrain's terms, scaled like a real ranch."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

# world/__init__.py imports bpy; proplayout.py itself is pure numpy, so load it on its own.
_spec = importlib.util.spec_from_file_location(
    "proplayout", Path(__file__).resolve().parents[1] / "world" / "proplayout.py"
)
assert _spec and _spec.loader
pl = importlib.util.module_from_spec(_spec)
sys.modules["proplayout"] = pl  # dataclasses look their module up
_spec.loader.exec_module(pl)

SWATH = {"x0": -60.0, "x1": 60.0, "y0": -54.0, "y1": 54.0}


def valley(x, y):
    """A north-south valley that rises to the north and steeply on its sides."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    return 0.12 * np.maximum(np.abs(x) - 60, 0) + 0.08 * np.maximum(y, 0)


def test_everything_stays_clear_of_the_swath():
    lay = pl.layout(valley, SWATH)
    d_road = pl.swath_distance(SWATH, lay.road[:, 0], lay.road[:, 1])
    assert d_road.min() >= pl.SWATH_CLEAR
    d_posts = pl.swath_distance(SWATH, lay.posts[:, 0], lay.posts[:, 1])
    assert d_posts.min() >= pl.SWATH_CLEAR
    for thing in (lay.pickup, lay.trough):
        assert pl.swath_distance(SWATH, *thing["pos"]) >= pl.SWATH_CLEAR


def test_pickup_parks_on_the_road_60_to_100_m_from_the_work():
    lay = pl.layout(valley, SWATH)
    p = lay.pickup["pos"]
    assert 60 - 3 <= pl.swath_distance(SWATH, *p) <= 100
    assert np.hypot(*(lay.road - p).T).min() < pl.ROAD_HALF


def test_road_is_a_smooth_drivable_track():
    lay = pl.layout(valley, SWATH)
    step = np.hypot(*np.diff(lay.road, axis=0).T)
    assert np.allclose(step[:-1], 1.0, atol=0.05)
    heading = np.unwrap(np.arctan2(*np.diff(lay.road, axis=0).T[::-1]))
    assert np.degrees(np.abs(np.diff(heading))).max() < 15  # no kinks, per metre
    h = valley(lay.road[:, 0], lay.road[:, 1])
    assert np.percentile(np.abs(np.diff(h)), 90) <= pl.ROAD_MAX_GRADE + 0.02


def test_fence_posts_every_three_and_a_half_metres_with_a_gate_on_the_road():
    lay = pl.layout(valley, SWATH)
    first = lay.fences[0]
    on = lay.posts[np.abs(lay.posts[:, 1] - first[0, 1]) < 0.01]
    gaps = np.diff(np.sort(on[:, 0]))
    assert np.median(gaps) == np.clip(np.median(gaps), 3.2, 3.8)
    assert lay.gate, "the fence crosses the road, so it needs a gate"
    assert np.hypot(*(lay.road - lay.gate["pos"]).T).min() < 1.0
    # No post stands in the road.
    d = np.hypot(
        lay.posts[:, None, 0] - lay.road[None, :, 0],
        lay.posts[:, None, 1] - lay.road[None, :, 1],
    )
    assert d.min() > pl.ROAD_HALF


def test_props_follow_the_swath():
    moved = {k: v + (200.0 if k in ("x0", "x1") else 0.0) for k, v in SWATH.items()}

    def shifted(x, y):
        return valley(np.asarray(x) - 200.0, y)

    a = pl.layout(valley, SWATH)
    b = pl.layout(shifted, moved)
    assert np.allclose(b.pickup["pos"], a.pickup["pos"] + [200.0, 0.0], atol=2.0)
