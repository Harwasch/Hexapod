"""The per-frame shutter: image motion measured on the ground, the rule, the smoothing."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settings
from shutter import ground_hits, image_motion, project, shutters


def flat(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.zeros_like(x)


def down(x: float, h: float = 100.0, fov: float = 40.0) -> dict:
    """A camera h metres over flat ground at (x, 0), looking nearly straight down."""
    return {"pos": [x, 0.0, h], "look": [x, 0.001, 0.0], "fov": fov}


def test_rays_land_on_the_ground():
    pts = ground_hits(down(0.0), 16 / 9, flat)
    assert len(pts) == 25
    assert np.allclose(pts[:, 2], 0.0, atol=1e-2)


def test_projection_spans_one_frame_height():
    cam = down(0.0)
    half = 100.0 * np.tan(np.radians(20.0))
    # Ground points at the top and bottom edges of the frame are one frame height apart.
    a, b = project(cam, 1.0, np.array([[0.0, half, 0.0], [0.0, -half, 0.0]]))
    assert abs(a[1] - b[1]) == pytest.approx(1.0, rel=1e-3)


def test_motion_is_speed_over_height():
    # 1 m a frame at 100 m, 40-degree fov: the ground slides 1 / (2 * 100 * tan 20) of a frame.
    cams = [down(float(i)) for i in range(5)]
    m = image_motion(cams, 16 / 9, flat)
    want = 1 / (2 * 100 * np.tan(np.radians(20.0)))
    assert m[2] == pytest.approx(want, rel=1e-3)
    # Twice as high, half the motion.
    high = image_motion([down(float(i), 200.0) for i in range(5)], 16 / 9, flat)
    assert high[2] == pytest.approx(want / 2, rel=1e-3)


def test_still_camera_has_no_motion():
    assert image_motion([down(0.0)] * 3, 16 / 9, flat) == [0.0, 0.0, 0.0]


def test_rule_shortens_only_the_overview():
    full = settings.MOTION_BLUR["motion_blur_shutter"]
    fast = 40 / 1080
    assert settings.shutter_rule(fast, "chase") == full
    assert settings.shutter_rule(fast, "overview") == pytest.approx(0.12)
    # Slow enough: the full 180 degrees.
    assert settings.shutter_rule(2 / 1080, "overview") == full
    # In between: a streak of `streak` frame heights.
    s = settings.shutter_rule(16 / 1080, "overview")
    assert s * 16 / 1080 == pytest.approx(settings.SHUTTER["streak"])


def test_smoothing_stays_inside_each_chapter():
    chapters = ["chase"] * 5 + ["overview"] * 10
    motion = [1.0] * 5 + [0.0] * 4 + [1.0] + [0.0] * 5
    out = shutters(motion, chapters, settings.shutter_rule, 5)
    assert out[:5] == [0.5] * 5
    # The one fast frame dips its neighbours a little, never down to the rule's raw value.
    assert min(out[5:]) > 0.12
    assert out[9] < 0.5


class FakeScene(dict):
    pass


def test_shutter_at_reads_the_table():
    scene = FakeScene(
        hex_film_shutter={"start": 0, "wide": [0.5, 0.2], "tall": [0.5, 0.3]}
    )
    assert settings.shutter_at(scene, "wide", 1) == 0.2
    assert settings.shutter_at(scene, "tall", 1) == 0.3
    # Outside the table, and without one: the default.
    assert settings.shutter_at(scene, "wide", 9) == 0.5
    assert settings.shutter_at(FakeScene(), "wide", 1) == 0.5
