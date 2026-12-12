"""The fleet round the Hub: robots parked in the bays or walking, the carrier on the ramp, the
drone on its pad. Each placement is one function, so a model can be swapped in one place.

Round 2: the real carrier (carrier/) parks outside under the -y wing; DESIGN.md says why.
"""

from __future__ import annotations

import math

import bpy
from mathutils import Matrix

from . import spec as S


def _attach(ob: bpy.types.Object, parent: bpy.types.Object, loc, yaw: float = 0.0, pitch: float = 0.0) -> None:
    ob.parent = parent
    ob.matrix_parent_inverse = Matrix.Identity(4)
    ob.location = loc
    ob.rotation_mode = "XYZ"
    ob.rotation_euler = (0.0, pitch, yaw)


# ---------------------------------------------------------------------------------------------
# Robots


def robot(coll, name: str, pose: str = "parked", phase: float = 0.0):
    """A Rangehand (robot.model, plain solar top) posed at its own origin, heading +x.

    pose "parked": body lowered onto the belly plate, feet drawn in, arms folded flat.
    pose "walking": mid-stride on level ground, one tripod lifted, arms folded."""
    from robot import lookdev, model, rig
    from robot import materials as RM

    r = model.build_model(coll, RM.make_all(), name, dock=False)
    arms, grips, rolls = lookdev.arm_poses()
    if pose == "parked":
        z = S.FOLD_BODY_Z
        ankles = [(x, y, S.ROBOT.FOOT_R) for x, y in S.FOLD_FEET]
        pitch = 0.0
    else:
        z = S.ROBOT.CENTER_HEIGHT - 0.012
        ankles = []
        for i, (x, y) in enumerate(S.ROBOT.FEET):
            if S.ROBOT.TRIPOD[i] == 0:
                ankles.append((x + 0.06 * math.cos(phase), y, S.ROBOT.FOOT_R + 0.07))
            else:
                ankles.append((x - 0.05, y, S.ROBOT.FOOT_R))
        pitch = 0.02
    body = rig.body_matrix((0.02 if pose != "parked" else 0.0, 0.0, z), 0.0, pitch, 0.0)
    rig.stand_static(r, body, ankles, 0.0, [(0, 0, 1)] * 6, arms, grips, rolls)
    return r


def dock_robots(coll, root, v: S.Variant, n: int) -> list:
    """Park `n` robots in the bays, nose to the +y wall (they walk in along the aisle and turn)."""
    out = []
    centre = 0.5 * (S.ROBOT_NOSE - S.ROBOT_TAIL)  # the shell's mid-length ahead of the body centre
    for k, (bx, by) in enumerate(S.bays(v)[:n]):
        r = robot(coll, f"hub_robot_bay{k}", "parked")
        _attach(r.root, root, (bx, by - centre, v.floor + 0.03), yaw=math.pi / 2)
        out.append(r)
    return out


def place_robot(coll, root, name: str, xy, yaw: float, pose: str = "parked", z: float = 0.0, phase: float = 0.0):
    """A robot outside, in the hub frame (on the outdoor charge mat, or walking out)."""
    r = robot(coll, name, pose, phase)
    _attach(r.root, root, (xy[0], xy[1], z), yaw=yaw)
    return r


# ---------------------------------------------------------------------------------------------
# Carrier


def carrier(scene, root, v: S.Variant, lift: str = "ramp", load: int = 2) -> bpy.types.Object:
    """The real carrier (carrier/, claude/film-carrier) parked outside along the -y wall under the
    -y wing, nose to the box's front end, its tail-lift toward the door end (spec.carrier_park):
    on charge from the wall coupler, `load` robots stowed, the tail-lift down as a ramp."""
    from carrier import build_carrier

    x, y, heading = S.carrier_park(v)
    ob = build_carrier(scene, (0.0, 0.0, 0.0), 0.0, payload="hexapods", name="hub_carrier", load=load,
                       lift=lift)
    _attach(ob, root, (x, y, 0.0), yaw=heading)
    return ob


# ---------------------------------------------------------------------------------------------
# Drone


def drone_on_pad(coll, root, v: S.Variant):
    """The film drone (drone.model) sat on the roof pad, props parked, no blur discs."""
    from drone import model as DM

    d = DM.build_model(coll, "hub_drone")
    for disc in d.discs:
        disc.hide_render = disc.hide_viewport = True
    px, py = S.pad_centre(v)
    _attach(d.root, root, (px, py, v.top + 0.016), yaw=math.radians(20))
    return d
