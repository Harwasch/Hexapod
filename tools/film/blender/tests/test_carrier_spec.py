"""The carrier's design numbers hold together: stable on a 30 % slope with margin, a stowed
hexapod fits its bay, the ramp is walkable, and the mass and energy budgets add up."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest

# carrier/__init__.py imports bpy; spec.py is pure Python, so load it on its own.
_P = Path(__file__).resolve().parents[1] / "carrier" / "spec.py"
_s = importlib.util.spec_from_file_location("carrier_spec", _P)
assert _s and _s.loader
spec = importlib.util.module_from_spec(_s)
sys.modules["carrier_spec"] = spec
_s.loader.exec_module(spec)

SLOPE = spec.STABILITY_SLOPE  # 30 % grade
MARGIN = 2.0  # tan(tip angle) at least twice the slope's


@pytest.mark.parametrize("loaded", [False, True])
@pytest.mark.parametrize("artic_deg", [0.0, 21.0, -42.0, 42.0])
def test_rigid_tip_angles_clear_a_30_percent_slope(loaded, artic_deg):
    a = math.radians(artic_deg)
    sup = spec.contacts(a)
    cgp = spec.combined_cg(loaded, a)
    for axis in ("x", "y"):
        tip = spec.tip_angle(sup, cgp, axis)
        assert math.tan(tip) >= MARGIN * math.tan(SLOPE), (axis, math.degrees(tip))


@pytest.mark.parametrize("module", ["front", "rear"])
@pytest.mark.parametrize("loaded", [False, True])
def test_each_module_alone_clears_the_slope(module, loaded):
    """The oscillating joint's worst case: each module tips about its own downhill tyre and
    the joint."""
    tip = spec.module_tip_angle(module, loaded)
    assert math.tan(tip) >= MARGIN * math.tan(SLOPE), math.degrees(tip)


def test_tip_angle_matches_the_textbook_case():
    """A rigid box on four contacts: tan(tip) = half track / CG height."""
    ht = spec.TRACK / 2
    sup = [(1, ht, 0), (-1, ht, 0), (-1, -ht, 0), (1, -ht, 0)]
    tip = spec.tip_angle(sup, (0.0, 0.0, 0.6), "x")
    assert tip == pytest.approx(math.atan(ht / 0.6), abs=1e-6)


def test_wheelbase_and_track_proportions():
    assert spec.WHEELBASE / spec.TRACK >= 1.3  # pitches less than it rolls on rough ground
    assert spec.OVERALL_W <= 1.6  # through a 20 ft container door with a hand either side
    assert spec.TRACK / 2 - spec.TYRE_W / 2 >= spec.RACK_W / 2  # the rack sits between tyres


def test_stowed_hexapod_fits_its_bay():
    env = spec.stow_envelope()
    clear_h = spec.TIER_PITCH - spec.SHELF_T
    assert env["top"] + 0.025 <= clear_h, env
    assert 2 * env["half_w"] + 0.06 <= spec.LANE_W, env  # 3 cm each side to the posts
    assert env["x_front"] - env["x_rear"] + 0.04 <= spec.BAY_L, env
    # Feet really reach the shelf and every knee is above the body's belly.
    for i in range(6):
        _, lift, bend, knee = spec.stow_leg(i)
        assert 0 < lift < math.pi and 0 < bend < math.pi
        assert knee[2] > spec.BELLY_Z


def test_top_tier_fits_under_the_roof_and_the_mast_under_a_container_door():
    assert spec.shelf_z(spec.TIERS - 1) + spec.TIER_PITCH - spec.SHELF_T <= spec.ROOF_Z
    assert spec.MAST_TOP + 0.02 < 2.28  # ISO 20 ft door opening height


def test_ramp_is_walkable():
    assert math.degrees(spec.ramp_angle()) <= 22.0


def test_budgets():
    curb = spec.mass(spec.items(False))
    assert 400 <= curb <= 600
    e = spec.day_energy_kwh()
    assert e["net"] < spec.BATTERY_KWH * spec.USABLE * 0.7  # a site day leaves 30 % reserve
    assert spec.drive_hours() > 5.0
