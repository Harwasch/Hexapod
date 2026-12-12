"""The Rangehand field operating base ("the Hub"): every number the model, layout and tests share.

Plain numbers and pure functions (no bpy), so the tests and DESIGN.md read the same values the
model is built from. Hub frame (Blender, Z up): origin on the ground under the box centre, x
along the box toward the doors, y to the left seen from the doors, z up.

The design language follows the landing page's hub (apps/web/src/landing/scene.js, "Hub: 20 ft
container or 16 ft trailer box"): ISO box or trailer box, fold-out solar wings of 1722 x 1134 mm
panels, telescoping mast, flat satellite dish, swinging doors, a carrier ramp in the lane.
DESIGN.md explains the choices and lists what is assumed.
"""

from __future__ import annotations

import importlib.util
import math
from dataclasses import dataclass
from pathlib import Path

BLENDER = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    """robot/spec.py and drone/spec.py on their own: their packages import bpy."""
    s = importlib.util.spec_from_file_location(name, BLENDER / rel)
    assert s and s.loader
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod


ROBOT = _load("hub_robot_spec", "robot/spec.py")
DRONE = _load("hub_drone_spec", "drone/spec.py")


# --- The box ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Variant:
    L: float  # outside length
    W: float  # outside width
    H: float  # outside height of the box itself
    base: float  # box bottom above the ground (cribbing, or the trailer's deck)
    floor_above_base: float  # interior floor above the box bottom
    cols: int  # panel columns per wing
    ramp: float  # ramp length
    tare: float  # empty box (kg)
    inner_W: float  # interior width
    inner_L: float  # interior length

    @property
    def top(self) -> float:
        return self.base + self.H

    @property
    def floor(self) -> float:
        return self.base + self.floor_above_base


VARIANTS = {
    # ISO 668 1CC 20 ft high-cube-less standard box: 6058 x 2438 x 2591, inside 5898 x 2352 x
    # 2393, tare ~2,200 kg. On four 150 mm timber cribs under the bottom corner castings.
    "container": Variant(6.058, 2.438, 2.591, 0.15, 0.16, 3, 2.0, 2200.0, 2.352, 5.898),
    # 16 ft enclosed cargo trailer box on a tandem-axle chassis: deck 0.86 m up, longer ramp.
    "trailer": Variant(4.877, 2.438, 2.44, 0.86, 0.12, 2, 3.0, 1450.0, 2.30, 4.75),
}
HERO = "container"  # DESIGN.md, "Which box"

WALL = 0.043  # (W - inner W) / 2 for the ISO box
CORNER = (0.178, 0.162, 0.118)  # ISO 1161 corner casting
CORRUGATION_PITCH = 0.278  # side-wall corrugation pitch (scene.js)
CORRUGATION_DEPTH = 0.036
CRIB = (0.36, 0.36)  # timber crib under each bottom corner casting (plan)

DOOR_OPENING = (2.343, 2.28)  # ISO door opening, width x height above the floor
DOOR_OPEN_DEG = 270.0  # leaves swing round flat against the side walls
DOOR_LEAF = DOOR_OPENING[0] / 2 + 0.03

# --- Interior: a carrier lane on the -y side, robot bays along the +y wall ------------------------
LANE_W = 1.30  # the carrier is 1.2 m wide (claude/film-carrier): 50 mm each side, kerb-guided
POWER_RACK_D = 0.60  # battery + inverter + compute cabinets across the closed (front) end
BAY_PITCH = 1.0  # bays along x
BAY_GAP_DOOR = 0.20  # clear strip inside the doors
BAY_SHELF_Z = 0.66  # swap-pack shelf above the bays, above the floor
SHELF_LEVELS = (0.66, 1.26, 1.80)  # shelves above the bays: swap packs, tools, seed and flagging
PACK = (0.30, 0.22, 0.16)  # a robot's swap pack (x, y, z)
PACKS_PER_BAY = 2  # on the shelf above each bay, charging
CHARGE_PAD = (0.36, 0.24)  # belly contact plate in each bay (spring pogo pins, robot lowers on it)


def interior(v: Variant) -> dict:
    """Interior extents: x0 (front wall face) .. x1 (door sill), -yi .. +yi."""
    return {"x0": -v.inner_L / 2, "x1": v.inner_L / 2, "yi": v.inner_W / 2}


def lane(v: Variant) -> tuple[float, float]:
    """Carrier lane, y from the -y wall to its kerb."""
    yi = v.inner_W / 2
    return (-yi, -yi + LANE_W)


def lane_centre(v: Variant) -> float:
    a, b = lane(v)
    return (a + b) / 2


def rack_depth(v: Variant) -> float:
    return v.inner_W / 2 - lane(v)[1]


def bays(v: Variant) -> list[tuple[float, float]]:
    """Bay centres (x, y): robots walk in from the lane, nose to the +y wall."""
    i = interior(v)
    x0 = i["x0"] + POWER_RACK_D + 0.05
    x1 = i["x1"] - BAY_GAP_DOOR
    n = int((x1 - x0) // BAY_PITCH)
    y = (lane(v)[1] + i["yi"]) / 2
    start = x1 - n * BAY_PITCH
    return [(start + BAY_PITCH * (k + 0.5), y) for k in range(n)]


# --- The robot, parked (folded): body lowered onto its belly plate, feet tucked in ------------------
FOLD_BODY_Z = 0.17  # body centre above the floor, parked
FOLD_FEET = tuple((0.75 * x, 0.80 * y) for x, y in ROBOT.FEET)  # nominal stance, drawn in
FOOT_PAD_R = 0.045  # rubber foot pad radius in plan
ROBOT_NOSE = ROBOT.LENGTH / 2  # nose ahead of the body centre
ROBOT_TAIL = ROBOT.TAIL  # tail behind it
ROBOT_MASS = 28.0  # kg, assumed (shell, six legs, two arms, 1 kWh pack)
ROBOT_PACK_KWH = 1.0  # assumed swap pack
ROBOT_CHARGE_KW = 0.35  # bay charger (1 kWh in about 3 h)
FOLDED_HEIGHT = 0.42  # top of the folded arms above the floor (look-dev measured, rounded up)


def folded_reach(i: int) -> float:
    """Hip-to-ankle distance of leg i in the parked pose (coxa end to ankle)."""
    hx, hy, hz = ROBOT.HIPS[i]
    fx, fy = FOLD_FEET[i]
    r = math.hypot(fx - hx, fy - hy) - ROBOT.COXA
    dz = (ROBOT.FOOT_R - FOLD_BODY_Z) - hz
    return math.hypot(r, dz)


def folded_footprint() -> tuple[float, float]:
    """Parked robot's plan extents: (length along its heading, width across)."""
    length = ROBOT_NOSE + ROBOT_TAIL
    xs = [x for x, _ in FOLD_FEET]
    length = max(length, max(xs) - min(xs) + 2 * FOOT_PAD_R)
    width = max(abs(y) for _, y in FOLD_FEET) * 2 + 2 * FOOT_PAD_R
    width = max(width, ROBOT.WIDTH)
    return length, width


# --- Solar wings -----------------------------------------------------------------------------------
PANEL = (1.722, 1.134)  # 108 half-cut-cell mono module, the common 400-415 W size
PANEL_W = 410.0  # STC watts, assumed
PANEL_KG = 21.5
PANEL_T = 0.035
WING_ROWS = 2
WING_T = 0.06  # panels plus the aluminium frame under them
WING_FRAME_KG = 55.0  # per wing: frame, hinges, struts
WING_DOWN_DEG = 8.0  # deployed: 8 degrees below horizontal, outward (sheds rain and dust)
STOW_STANDOFF = 0.03  # lower stowed wing above the roof
WING_GAP_DOOR = 0.03  # stowed wings end this far short of the door end


def wing_size(v: Variant) -> tuple[float, float]:
    """(length along x, depth out from the hinge)."""
    return (v.cols * PANEL[0] + 0.08, WING_ROWS * PANEL[1] + 0.06)


def wing_x(v: Variant) -> tuple[float, float]:
    length, _ = wing_size(v)
    x1 = v.L / 2 - WING_GAP_DOOR
    return (x1 - length, x1)


def wing_hinge(v: Variant, side: int) -> tuple[float, float]:
    """(y, z) of the hinge line of the wing on `side` (+1 or -1). The +y wing stows first (lower),
    the -y wing on top of it; both stow glass-down, so transit grit never touches the glass."""
    z = v.top + STOW_STANDOFF + (WING_T / 2 if side > 0 else 1.5 * WING_T + 0.01)
    return (side * (v.W / 2 - 0.01), z)


def wing_angle(u: float) -> float:
    """Rotation of a wing about its hinge, stowed (u = 0) to deployed (u = 1), radians. The wing
    turns outward over the top, through vertical, and comes to rest WING_DOWN_DEG below
    horizontal outside, glass up. In Blender the pivot's x rotation is -side * this."""
    return math.radians((180.0 + WING_DOWN_DEG) * max(0.0, min(1.0, u)))


def wing_dir(side: int, u: float) -> tuple[float, float]:
    """(y, z) unit direction from the hinge to the far edge."""
    a = wing_angle(u)
    return (-side * math.cos(a), math.sin(a))


def wing_corners(v: Variant, side: int, u: float) -> list[tuple[float, float, float]]:
    """The wing's four corners (x, y, z) at deployment u (hinge edge first)."""
    x0, x1 = wing_x(v)
    _, depth = wing_size(v)
    hy, hz = wing_hinge(v, side)
    dy, dz = wing_dir(side, u)
    fy, fz = hy + dy * depth, hz + dz * depth
    return [(x0, hy, hz), (x1, hy, hz), (x1, fy, fz), (x0, fy, fz)]


def solar_kwp(v: Variant) -> float:
    return 2 * WING_ROWS * v.cols * PANEL_W / 1000.0


# Site: the film's oak bench, Santa Ynez Valley, 34.68 N (tools/film/site/sources.py).
SITE_LAT = 34.684483
# Global horizontal irradiation, kWh/m2/day (NREL NSRDB-class figures for the Santa Maria /
# Santa Ynez area, rounded): annual mean, June, December. Assumed, not measured.
PSH = {"annual": 5.5, "june": 7.6, "december": 2.9}
PERFORMANCE_RATIO = 0.78  # heat, soiling, wiring, MPPT and battery round trip
TILT_LOSS = 0.02  # the two wings tilt 8 degrees opposite ways: about +2 % / -6 %, net -2 %


def daily_kwh(v: Variant, season: str = "annual") -> float:
    return solar_kwp(v) * PSH[season] * PERFORMANCE_RATIO * (1 - TILT_LOSS)


# --- Battery and loads -------------------------------------------------------------------------------
BATTERY_MODULE_KWH = 5.12  # 51.2 V 100 Ah LFP server-rack module
BATTERY_MODULES = 6
BATTERY_MODULE_KG = 46.0
BATTERY_DOD = 0.9
INVERTER_KW = 8.0  # 48 V inverter/charger with a generator input
CARRIER_CHARGE_KW = 3.3  # lane-end coupler (J1772-class level 2)

# Daily energy (kWh/day) on a working day; DESIGN.md has the reasoning for each.
LOADS = {
    "robots: 5 packs recharged (1 kWh each)": 5.0,
    "carrier: half its 12 kWh pack": 6.0,
    "drone: 8 flights x 0.09 kWh": 0.7,
    "satellite terminal (60 W avg)": 1.4,
    "compute and radios (90 W)": 2.2,
    "cabinet fans, BMS, standby (40 W)": 1.0,
    "lights (dusk and dawn)": 0.3,
}
STANDBY = ("satellite terminal (60 W avg)", "compute and radios (90 W)",
           "cabinet fans, BMS, standby (40 W)")


def battery_kwh() -> float:
    return BATTERY_MODULE_KWH * BATTERY_MODULES


def load_kwh() -> float:
    return sum(LOADS.values())


def autonomy_days() -> float:
    """Days the bank carries the always-on loads alone, with no sun."""
    return battery_kwh() * BATTERY_DOD / sum(LOADS[k] for k in STANDBY)


# --- Ramp, mast, dish, roof pad ---------------------------------------------------------------------
RAMP_W = 1.30
RAMP_T = 0.05
CARRIER_SIZE = (2.0, 1.2, 1.5)  # the stand-in: claude/film-carrier's box (length, width, height)
CARRIER_MAX_RAMP_DEG = 15.0  # assumed until carrier/spec.py lands (NOTES.md: swap)


def ramp_angle(v: Variant) -> float:
    """Deployed ramp slope, degrees: the floor height over the ramp length."""
    return math.degrees(math.asin(v.floor / v.ramp))


MAST_STOWED = 0.10  # top of the stowed mast above the roof
MAST_DEPLOYED = 3.2  # top above the roof, deployed
MAST_SECTIONS = (0.055, 0.045, 0.036)  # radii
DISH = (0.594, 0.383)  # flat phased-array terminal (no brand)
DISH_TILT_DEG = 25.0


def mast_at(v: Variant) -> tuple[float, float]:
    """On the front wall's outside, near the -y corner."""
    return (-v.L / 2 - 0.09, -v.W / 2 + 0.35)


def dish_at(v: Variant) -> tuple[float, float]:
    """In the roof strip the stowed wings leave at the front end."""
    x0, _ = wing_x(v)
    return ((-v.L / 2 + x0) / 2, v.W / 2 - 0.55)


PAD = 1.0  # drone pad, a square of this side on the roof
PAD_X_FROM_DOOR = 1.1


def pad_centre(v: Variant) -> tuple[float, float]:
    return (v.L / 2 - PAD_X_FROM_DOOR, 0.0)


# --- Outside, deployed -------------------------------------------------------------------------------
PERIMETER = (16.0, 11.0)  # flagged rope line round the hub, ground plan (x, y)
PERIMETER_OFFSET = (2.4, 0.0)  # its centre from the hub's (toward the doors)
STAKE_SPACING = 2.7
ESTOP_H = 1.1
OUT_PAD = 1.2  # outdoor charge mat (square) for a robot, beside the ramp
DESK = (1.2, 0.5, 0.92)  # fold-down operator shelf on the +y wall: length, depth, height


def out_pad_centre(v: Variant) -> tuple[float, float]:
    return (v.L / 2 + 1.4, v.W / 2 + 0.9)


def estop_at(v: Variant) -> tuple[float, float]:
    return (v.L / 2 + 0.35, lane(v)[0] - 0.55)


def desk_at(v: Variant) -> tuple[float, float]:
    return (0.6, v.W / 2 + DESK[1] / 2 + 0.01)


# --- Mass ---------------------------------------------------------------------------------------------
def mass_budget(v: Variant, robots: int | None = None) -> dict[str, float]:
    n = len(bays(v)) if robots is None else robots
    return {
        "box (tare)": v.tare,
        "solar panels": 2 * WING_ROWS * v.cols * PANEL_KG,
        "wing frames, hinges, struts": 2 * WING_FRAME_KG,
        "battery modules": BATTERY_MODULES * BATTERY_MODULE_KG,
        "cabinets, inverter, compute": 180.0,
        "bay racking, shelves, chargers": 220.0,
        "ramp, mast, dish, weather": 140.0,
        "swap packs": n * PACKS_PER_BAY * 7.5,
        "robots": n * ROBOT_MASS,
        "carrier (assumed)": 450.0,
    }


def transport_envelope(v: Variant) -> tuple[float, float, float]:
    """Packed (L, W, H above the box bottom): wings stowed on the roof, mast down, doors shut."""
    top = wing_hinge(v, -1)[1] + WING_T / 2 - v.base
    return (v.L + 0.12, v.W, max(top, v.H + MAST_STOWED))


# --- Deployment sequence ------------------------------------------------------------------------
# One `deployed` value 0..1 drives every moving part, in the order a crew of one sets up:
# doors, ramp down, wings out, mast up, dish raised. (start, end) of each part's own 0..1.
STAGES = {
    "doors": (0.0, 0.2),
    "ramp": (0.15, 0.35),
    "wings": (0.3, 0.8),
    "mast": (0.6, 0.95),
    "dish": (0.8, 1.0),
}


def stages(deployed: float) -> dict[str, float]:
    out = {}
    for k, (a, b) in STAGES.items():
        out[k] = max(0.0, min(1.0, (deployed - a) / (b - a)))
    return out
