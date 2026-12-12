"""The fleet round the Hub: robots parked in the bays or walking, the carrier on the ramp, the
drone on its pad. Each placement is one function, so a model can be swapped in one place.

The carrier is a STAND-IN box (claude/film-carrier builds the real one in parallel): only
`carrier()` below knows that. NOTES.md says what to change when both branches are merged.
"""

from __future__ import annotations

import math

import bpy
from mathutils import Matrix, Vector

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
    """Park `n` robots in the bays, nose to the +y wall (they walk in from the lane and turn)."""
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
# Carrier (STAND-IN)


def carrier(coll, root, v: S.Variant, on_ramp: float = 0.5) -> bpy.types.Object:
    """The wheeled carrier on the ramp, part way up (`on_ramp`: 0 at the foot, 1 at the sill).

    STAND-IN: a 2.0 x 1.2 x 1.5 m box named `carrier_STANDIN`. To swap in claude/film-carrier's
    model, replace the body of this function with `carrier.build_carrier(scene, location,
    heading, payload=...)` and keep the placement maths (NOTES.md)."""
    ln, w, h = S.CARRIER_SIZE
    theta = math.radians(S.ramp_angle(v))
    sill = Vector((v.L / 2 - 0.12, S.lane_centre(v), v.floor))
    down = Vector((math.cos(theta), 0.0, -math.sin(theta)))
    s = v.ramp * (1 - on_ramp)  # distance from the sill down the ramp to the carrier's middle
    mid = sill + down * s
    ob = _standin_box(coll, "carrier_STANDIN", (ln, w, h))
    # Facing out of the box (driving down to work), nose along +x.
    _attach(ob, root, tuple(mid), yaw=0.0, pitch=theta)
    return ob


def _standin_box(coll, name, size) -> bpy.types.Object:
    import bmesh

    ln, w, h = size
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(ln, w, h), verts=bm.verts)
    bmesh.ops.translate(bm, vec=(0, 0, h / 2), verts=bm.verts)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    mat = bpy.data.materials.get("HUB_standin") or bpy.data.materials.new("HUB_standin")
    mat.use_nodes = True
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.18, 0.2, 0.22, 1.0)
    b.inputs["Roughness"].default_value = 0.6
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    mod = ob.modifiers.new("bevel", "BEVEL")
    mod.width = 0.04
    mod.segments = 2
    coll.objects.link(ob)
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
