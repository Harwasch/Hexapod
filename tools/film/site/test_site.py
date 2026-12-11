"""The site's pure parts: the film frame, the imagery's sun, crown segmentation and the fill.

uv run --with pytest,numpy,scipy,scikit-image pytest -q tools/film/site
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import prepare
import sources


def test_film_frame_round_trips_and_points_up_the_slope_north_north_west():
    x, y = 37.5, -12.25
    e, n = prepare.to_utm(x, y)
    bx, by = prepare.to_film(e, n)
    assert math.isclose(bx, x, abs_tol=1e-9) and math.isclose(by, y, abs_tol=1e-9)
    assert prepare.to_utm(0, 0) == sources.CENTRE
    # Film +y (up the slope) is true bearing 360 - rotation (357 degrees).
    e, n = prepare.to_utm(0, 1)
    bearing = (
        math.degrees(math.atan2(e - sources.CENTRE[0], n - sources.CENTRE[1])) % 360
    )
    assert math.isclose(bearing, 360 - sources.ROTATION_DEG, abs_tol=1e-9)


def test_window_box_holds_the_rotated_square():
    b = sources.box(1000, 0.6, (768756.0, 3849570.0))
    for x, y in ((-1000, -1000), (1000, -1000), (1000, 1000), (-1000, 1000)):
        e, n = prepare.to_utm(x, y)
        assert b[0] <= e <= b[2] and b[1] <= n <= b[3]
    # Snapped to the imagery's own 0.6 m grid.
    assert math.isclose(((b[0] - 768756.0) / 0.6) % 1, 0, abs_tol=1e-6)


def test_sun_path_on_the_imagery_day():
    path = list(prepare.sun_path(34.7, 196))
    top = max(el for _, el in path)
    # Solar noon on 15 July at 34.7 N: 90 - 34.7 + 21.4 degrees of declination.
    assert 76 < top < 77.5
    noon = max(path, key=lambda p: p[1])
    assert abs(noon[0] - 180) < 1
    morning = path[0]
    assert 80 < morning[0] < 110  # east in the morning


def test_crowns_split_into_single_trees_and_skip_the_swath():
    step = 0.5
    xs = np.arange(-100, 100, step)
    x, y = np.meshgrid(xs, xs)
    # Two touching 12 m crowns west of the swath, one 8 m crown inside it.
    mask = (np.hypot(x + 80, y) < 6) | (np.hypot(x + 69, y) < 6) | (np.hypot(x, y) < 4)
    labels = prepare.segment_crowns(mask, step)
    img = np.zeros((4, *mask.shape), np.float32) + 80
    oaks, small = prepare.oaks_from(labels, img, xs, xs, step)
    assert len(oaks) == 2
    for o in oaks:
        assert -86 < o["x"] < -63 and abs(o["y"]) < 2
        assert 9 < o["crown"] < 14
    assert small == []


def test_fill_replaces_the_hole_with_its_surroundings():
    img = (
        np.ones((3, 80, 80), np.float32) * np.array([100.0, 90.0, 60.0])[:, None, None]
    )
    hole = np.zeros((80, 80), bool)
    hole[30:50, 30:50] = True
    img[:, hole] = 10
    out = prepare.fill(img, hole, 0.5)
    assert np.allclose(out[:, hole], img[:, 0, 0][:, None], atol=1e-3)
    assert np.array_equal(out[:, ~hole], img[:, ~hole])


def test_swath_distance():
    assert prepare.swath_distance(0, 0) == 0
    assert math.isclose(prepare.swath_distance(63, 58), 5.0)
