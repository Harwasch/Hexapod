"""The urban still's set: the robot stands on it believably and the cameras frame it as briefed."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

BLENDER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BLENDER))

from urban import layout as L

# robot/__init__.py imports bpy; spec.py itself is plain numbers, so load it on its own.
_spec = importlib.util.spec_from_file_location("rh_spec", BLENDER / "robot" / "spec.py")
assert _spec and _spec.loader
spec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spec)


@pytest.fixture(scope="module")
def stance():
    return L.stance(spec.FEET, spec.FOOT_R, spec.CENTER_HEIGHT, nudge=L.FOOT_NUDGE)


def test_hdri_rotation_puts_the_sun_where_asked():
    for az in (0.0, 1.0, L.SUN_AZIMUTH, -2.5):
        d = L.sun_direction(L.hdri_rotation(az))
        got = math.atan2(d[1], d[0])
        assert abs((got - az + math.pi) % (2 * math.pi) - math.pi) < 1e-9
        assert math.degrees(math.asin(d[2])) == pytest.approx(L.HDRI_SUN_ELEV)


def test_street_section_heights():
    assert float(L.ground_z(-5.0, 0.0)) == 0.0  # sidewalk top (an unheaved slab)
    assert float(L.ground_z(0.0, L.KERB[0] + 0.05)) == 0.0
    assert float(L.ground_z(0.0, 6.0)) == L.ROAD_Z
    edge = L.verge_z(np.linspace(-10, 10, 200), np.full(200, L.VERGE[0] + 0.01))
    # The verge soil sits below the slabs at their edge, never above them.
    assert np.all(edge < 0.0) and np.all(edge > -0.08)


def test_heaved_slab_is_a_trip_lip_not_a_ramp():
    x0 = L.HEAVE["slab"] * L.SLAB
    top = L.slab_top(np.array([x0 + 0.01, x0 + L.SLAB - 0.01]))
    assert 0.0 < top[0] < top[1] <= 0.035
    assert float(L.slab_top(x0 - 0.01)) == 0.0


def test_feet_straddle_the_sidewalk_edge(stance):
    left = [f for i, f in enumerate(stance.feet) if spec.FEET[i][1] > 0]
    right = [f for i, f in enumerate(stance.feet) if spec.FEET[i][1] < 0]
    assert all(L.VERGE[0] < y < L.VERGE[1] for _, y, _ in left)
    assert all(L.SIDEWALK[0] < y < L.SIDEWALK[1] for _, y, _ in right)
    for x, y, z in right:
        assert not L.on_joint(x), f"foot in a sidewalk joint at x={x:.3f}"
    for x, y, z in stance.feet:
        assert z == pytest.approx(float(L.ground_z(x, y)) + spec.FOOT_R)


def test_body_height_within_leg_reach(stance):
    for x, y, z in stance.feet:
        h = stance.body[2] - z
        assert (
            spec.CENTER_HEIGHT - spec.FOOT_R - 0.06
            < h
            < spec.CENTER_HEIGHT - spec.FOOT_R + 0.06
        )


def test_litter_is_on_the_right_ground():
    assert L.VERGE[0] < L.WRAPPER[1] < L.VERGE[1]
    assert all(L.SIDEWALK[0] < y < L.SIDEWALK[1] for _, y in L.BUTTS)
    assert L.GUTTER[0] < L.GUTTER_CAN[1] < L.GUTTER[1]
    assert L.VERGE[0] < L.BOTTLE[1] < L.VERGE[1]
    assert float(L.ground_z(-1.0, 2.7)) == L.ROAD_Z + 0.008  # the gutter pan


@pytest.mark.parametrize("name", sorted(L.CAMERAS))
def test_cameras_frame_the_robot(name):
    c = L.CAMERAS[name]
    assert 35.0 <= c["lens"] <= 50.0
    pos, look, focus = (np.array(v, float) for v in (c["pos"], c["look"], L.FOCUS))
    fwd = (look - pos) / np.linalg.norm(look - pos)
    to = focus - pos
    dist = float(np.linalg.norm(to))
    assert 3.0 < dist < 4.6
    w, h = c["resolution"]
    # Full frame: 36 mm on the long side.
    half_w = math.atan(36 / 2 / c["lens"] * (1 if w >= h else w / h))
    ang = math.acos(float(fwd @ to) / dist)
    assert ang < 0.4 * half_w  # the robot near the centre of the frame
    # The robot's span (~1.05 m across its feet) fills 30-65 % of the frame's width.
    frac = 1.05 / (2 * dist * math.tan(half_w))
    assert 0.3 < frac < 0.65


def test_background_turn_keeps_the_sun_turn_separate():
    """The camera-ray background is turned on its own; the light keeps SUN_AZIMUTH."""
    assert L.hdri_rotation(L.BG_AZIMUTH, L.BG_U) != pytest.approx(L.hdri_rotation())
    d = L.sun_direction(L.hdri_rotation())
    assert math.atan2(d[1], d[0]) == pytest.approx(L.SUN_AZIMUTH)
    assert 0 < L.BG_DROP < math.radians(12)


def test_equirect_convention_matches_the_render_check():
    """Column 0.6 (the sun) shows at -36 degrees unrotated: a test render's pole shadow fell
    toward +148 degrees (tools/film/blender/urban/layout.py, hdri_azimuth)."""
    assert math.degrees(L.hdri_azimuth(0.6)) == pytest.approx(-36.0)
    d = L.sun_direction(0.0)
    assert math.degrees(math.atan2(d[1], d[0])) == pytest.approx(-36.0, abs=0.1)


def _turret_world(stance, k):
    """Arm k's turret in world xy/z (heading only; the 2.5-degree pitch moves it < 1.5 cm)."""
    tx, ty, tz = spec.turret(k)
    c, s = math.cos(stance.heading), math.sin(stance.heading)
    bx, by, bz = stance.body
    return np.array((bx + c * tx - s * ty, by + s * tx + c * ty, bz + tz))


def test_left_arm_reaches_the_wrapper(stance):
    # robot/build.py: the grasp point lies at most about 0.7 m from its arm's turret.
    w = np.array((*L.WRAPPER, float(L.ground_z(*L.WRAPPER)) + 0.03))
    assert np.linalg.norm(w - _turret_world(stance, 0)) < 0.68


def test_wear_is_on_the_sidewalk():
    pts = [p for c in L.CRACKS for p in c] + list(L.GUM) + [c for c, _, _ in L.STAINS]
    assert all(L.SIDEWALK[0] <= y <= L.SIDEWALK[1] for _, y in pts)
