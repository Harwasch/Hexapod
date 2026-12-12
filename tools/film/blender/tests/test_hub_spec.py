"""The Hub's numbers hold together: the robots fit the bays, the wings clear the roof pad, the
carrier can climb the ramp, and the packed box is road-legal."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hub import spec as S

V = S.VARIANTS[S.HERO]


def test_parked_robot_fits_a_bay_with_room_to_walk_in():
    length, width = S.folded_footprint()
    # Nose to the wall: its length across the rack, its width along the bay pitch.
    assert length + 0.1 <= S.rack_depth(V)
    assert width + 0.15 <= S.BAY_PITCH
    # Folded arms clear the swap-pack shelf above.
    assert S.FOLDED_HEIGHT + 0.15 <= S.BAY_SHELF_Z


def test_parked_legs_are_reachable():
    lo = abs(S.ROBOT.FEMUR - S.ROBOT.TIBIA)
    for i in range(6):
        assert lo + 0.02 < S.folded_reach(i) < S.ROBOT.REACH


def test_bays_fit_between_power_rack_and_doors():
    i = S.interior(V)
    bays = S.bays(V)
    assert len(bays) == 5
    assert bays[0][0] - S.BAY_PITCH / 2 >= i["x0"] + S.POWER_RACK_D
    assert bays[-1][0] + S.BAY_PITCH / 2 <= i["x1"]


def test_carrier_fits_the_lane_and_door():
    _ln, w, h = S.CARRIER_SIZE
    a, b = S.lane(V)
    assert w + 0.08 <= b - a
    assert S.RAMP_W >= w + 0.08
    assert h + 0.2 <= S.DOOR_OPENING[1]


def test_ramp_is_within_the_carriers_climb_limit():
    assert S.ramp_angle(V) <= S.CARRIER_MAX_RAMP_DEG
    # The trailer box's floor is too high for its 3 m ramp: a reason the container is the hero.
    assert S.ramp_angle(S.VARIANTS["trailer"]) > S.CARRIER_MAX_RAMP_DEG


def test_deployed_wings_clear_the_roof_pad_and_the_dish():
    _px, py = S.pad_centre(V)
    for side in (1, -1):
        corners = S.wing_corners(V, side, 1.0)
        inner = min(abs(c[1]) for c in corners)
        assert inner >= V.W / 2 - 0.02
        assert inner - abs(py) > S.PAD / 2 + 0.5  # rotor clearance round the pad
        # Glass sits below the roof edge on the way out: nothing over the pad's approach cone.
        assert max(c[2] for c in corners) <= S.wing_hinge(V, side)[1] + 1e-6
        # Deployed 8 degrees below horizontal.
        far = corners[2]
        slope = math.degrees(math.atan2(corners[1][2] - far[2], abs(far[1] - corners[1][1])))
        assert slope == pytest.approx(S.WING_DOWN_DEG, abs=0.01)


def test_stowed_wings_stay_on_the_roof_and_leave_the_dish_strip():
    for side in (1, -1):
        for x, y, _z in S.wing_corners(V, side, 0.0):
            assert abs(y) <= V.W / 2
            assert abs(x) <= V.L / 2
    x0, _ = S.wing_x(V)
    dx, _ = S.dish_at(V)
    assert dx + S.DISH[1] / 2 < x0 - 0.05
    assert dx - S.DISH[1] / 2 > -V.L / 2


def test_packed_box_is_road_legal_on_a_tilt_deck():
    _L, W, H = S.transport_envelope(V)
    assert W <= 2.59  # 102 in, US federal width
    assert H + 1.1 <= 4.11  # on a ~1.1 m tilt deck, under 13 ft 6 in
    assert sum(S.mass_budget(V).values()) < 6000  # within a class 6-7 rollback's payload


def test_power_budget_balances_on_an_average_day():
    assert S.solar_kwp(V) == pytest.approx(4.92)
    assert S.daily_kwh(V, "annual") > S.load_kwh()
    assert S.autonomy_days() > 4


def test_deployment_runs_in_order():
    order = list(S.STAGES)
    for d in (0.0, 0.1, 0.25, 0.5, 0.7, 0.9, 1.0):
        st = S.stages(d)
        assert all(0.0 <= st[k] <= 1.0 for k in order)
    assert all(v == 0 for v in S.stages(0).values())
    assert all(v == 1 for v in S.stages(1).values())
    # Never wings before the doors are open.
    for d in [k / 100 for k in range(101)]:
        st = S.stages(d)
        assert st["wings"] == 0 or st["doors"] == 1
