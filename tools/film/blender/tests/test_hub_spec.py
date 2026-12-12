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


def test_the_real_carrier_cannot_share_the_box_with_the_bays():
    """Why it parks outside: its tyres plus a person's clearance and one parked robot's depth
    are wider than the box inside (DESIGN.md, "Where the carrier lives")."""
    _ln, w, _h = S.CARRIER_SIZE
    assert w == pytest.approx(1.58)
    length, _ = S.folded_footprint()
    assert w + 2 * 0.1 + length + 0.1 > V.inner_W


def test_robots_walk_the_aisle_and_the_ramp():
    a, b = S.lane(V)
    assert S.WALK_W + 0.2 <= b - a  # a robot in full stance, with room to turn into a bay
    assert S.WALK_W + 0.2 <= S.RAMP_W
    assert S.AISLE_CLEAR_H >= S.ROBOT.CENTER_HEIGHT + 0.25  # parts wall clears a walking robot
    # The box's ramp is shallower than the carrier's own tail-lift ramp, which the robots walk.
    assert S.ramp_angle(V) < S.ROBOT_RAMP_DEG == pytest.approx(20.9, abs=0.1)


def test_parked_carrier_sits_under_the_wing_clear_of_struts_ramp_and_kit():
    x0, x1, y0, y1 = S.carrier_footprint(V)
    h_roof = S.CARRIER_SIZE[2]
    wx0, wx1 = S.wing_x(V)
    _, depth = S.wing_size(V)
    # Under the wing: inside its reach, its front end under cover, roof and mast below the glass.
    assert y0 >= -(V.W / 2 + depth) and y1 <= -V.W / 2 - 0.3
    assert x0 >= wx0 and x1 - wx1 < 0.6
    mast_y = (y0 + y1) / 2
    assert S.wing_z_at(V, -1, y1) - h_roof >= 1.0
    assert S.wing_z_at(V, -1, mast_y) - S.CARRIER_MAST_TOP >= 0.5
    # Wing struts stand outside the carrier's length, and high enough that it drives off forward
    # under the one ahead of its nose.
    for xs in S.strut_xs(V):
        assert xs < x0 - 0.2 or xs > x1 + 0.2
    (wy, wz), (ty, tz) = S.strut_line(V, -1)

    def strut_z(y):
        return wz + (y - wy) / (ty - wy) * (tz - wz)

    assert strut_z(y1) - h_roof >= S.STRUT_CLEAR + 0.2
    assert strut_z(mast_y) - S.CARRIER_MAST_TOP >= 0.5
    # The box's ramp (in the aisle, -y side) and the carrier do not overlap.
    a, _b = S.lane(V)
    assert y1 < a - 0.5
    # The coupler sits on the wall beside the carrier's front module, the e-stop by the ramp foot.
    cx, cy = S.coupler_at(V)
    assert x0 < cx < x1 and y1 < cy < -V.W / 2
    ex, ey = S.estop_at(V)
    assert not (x0 - 0.3 < ex < x1 + 0.3 and y0 - 0.3 < ey < y1 + 0.3)
    # Inside the perimeter.
    pw, ph = S.PERIMETER
    cx0, cy0 = S.PERIMETER_OFFSET
    assert cx0 - pw / 2 < x0 and x1 + S.CARRIER.LIFT_L + S.CARRIER.FLAP_L < cx0 + pw / 2
    assert y0 > cy0 - ph / 2


def test_carrier_climbs_the_pad_and_hub_power_covers_its_day():
    assert S.CARRIER_MAX_SLOPE_DEG == pytest.approx(16.7, abs=0.05)
    day = S.LOADS["carrier: its site day's net use (carrier/spec.py)"]
    assert day == pytest.approx(S.CARRIER.day_energy_kwh()["net"], abs=0.05)
    assert S.CARRIER_CHARGE_KW * 4 > S.CARRIER.BATTERY_KWH * 0.5  # half a pack back in under 4 h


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
