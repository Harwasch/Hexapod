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


def test_swales_go_grey_green_and_ridges_stay():
    step = 1.0
    xs = np.arange(-50, 50, step)
    x, _ = np.meshgrid(xs, xs)
    z = -1.5 * np.exp(-((x / 6) ** 2))  # a swale along y at x = 0
    rgb = np.ones((3, len(xs), len(xs)), np.float32) * 200
    out = prepare.swale_tint(rgb, z, step)
    mid = out[:, 50, 50]
    assert mid[0] < 200 * 0.95 and mid[0] < mid[1]  # red down most: grey-green
    assert np.allclose(out[:, 50, 0], 200)  # the open slope beside it: no tint


def test_terraces_run_on_slopes_only_and_skip_the_swath_and_oaks():
    step = 1.0
    xs = np.arange(-150, 150, step) + 0.5
    x, y = np.meshgrid(xs, xs)
    z = np.where(x < 0, 0.05 * y, 0.35 * y)  # gentle west, steep east
    tree = np.hypot(x - 120, y) < 5
    mask, slope = prepare.terraces(z, tree, xs, step)
    at = lambda px, py: mask[int(py + 150), int(px + 150)]
    assert at(-120, 100) == 0  # 5 % slope: no trails
    assert at(100, 100) > 0.99  # 35 %: full strength
    assert at(10, 0) == 0  # inside the swath
    assert at(120, 0) == 0  # under an oak
    assert math.isclose(float(slope[250, 250]), 0.35, abs_tol=1e-6)


def test_shrubs_come_as_clumps_clear_of_the_swath():
    step = 0.5
    xs = np.arange(-200, 200, step)
    x, y = np.meshgrid(xs, xs)
    brush = (np.hypot(x - 120, y - 40) < 12) | (np.hypot(x, y) < 20)
    shrubs = prepare.shrubs_from(brush, [], xs, xs, step, [])
    assert shrubs
    for s in shrubs:
        assert prepare.swath_distance(s["x"], s["y"]) >= prepare.SWATH_MARGIN
        assert math.hypot(s["x"] - 120, s["y"] - 40) < 16
    # Bushes stand in groups: most have a neighbour within 2.5 m.
    p = np.array([(s["x"], s["y"]) for s in shrubs])
    d = np.hypot(*(p[:, None] - p[None]).transpose(2, 0, 1)) + np.eye(len(p)) * 1e9
    assert (d.min(1) < 2.5).mean() > 0.8
