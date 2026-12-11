"""build_drone: the overwatch drone on the hero robot, keyed from lift-off to landing.

    from drone import build_drone
    build_drone(scene, dock_name="drone_dock", launch_frame=125, land_frame=520,
                ground=world.terrain.sample, grass=grass_object)

The dock is a Blender Empty named exactly `drone_dock` at the pad centre, +Z up, parented to
the robot's body (the robot owns it). If the scene has none yet, `ensure_dock` puts a stand-in
pad and empty on the current robot's deck, so the drone can be built against the contract now.
"""

from __future__ import annotations

import math

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector

from . import camera, downwash, flight, model, spec

DOCK = "drone_dock"
PAD = 0.30  # stand-in pad, square (m)
PAD_T = 0.012
# The film's moment: the robot stands still at its first pull (frames ~125-195) and again for
# the second (209-277); after 296 the overview is a time-lapse and it runs whole rows a second.
# The drone lifts off at the first pull, flies its pass in screen time, and lands at the end,
# where the robot has stopped (504 on).
LAUNCH = 125
LAND = 520


# ---------------------------------------------------------------------------------------------
# The dock


def find_body(robot_name: str = "Rangehand") -> bpy.types.Object | None:
    for ob in bpy.data.objects:
        if "rangehand_body" in ob and (ob.name == robot_name or robot_name in ob.name):
            return bpy.data.objects.get(ob["rangehand_body"])
    root = bpy.data.objects.get(robot_name)
    if root is not None:
        return bpy.data.objects.get(root.get("rangehand_body", "")) or root
    return bpy.data.objects.get("robot_placeholder")


def _local_chain(ob: bpy.types.Object, stop: bpy.types.Object) -> Matrix:
    m = Matrix.Identity(4)
    while ob is not None and ob != stop:
        m = ob.matrix_parent_inverse @ ob.matrix_basis @ m
        ob = ob.parent
    return m


def ensure_dock(
    scene, name: str = DOCK, robot_name: str = "Rangehand"
) -> bpy.types.Object:
    """The robot's dock empty; a stand-in (pad + empty on the deck) if the robot has none."""
    dock = bpy.data.objects.get(name)
    if dock is not None:
        return dock
    body = find_body(robot_name)
    if body is None:
        raise RuntimeError("no robot body to put a stand-in drone dock on")
    # The stand-in sits over the rear deck, clear of the arm turret; it takes the deck's highest
    # point inside its footprint. The real robot (claude/film-robot4) has no mast; hide this one's.
    cx = -0.1
    top = 0.0
    for ob in body.children_recursive:
        if ob.type != "MESH" or ob.name.startswith(("RH_mast", "RH_head", "RH_lidar")):
            continue
        if ob.parent != body:
            continue
        m = _local_chain(ob, body)
        for v in ob.data.vertices:
            p = m @ v.co
            if abs(p.x - cx) < PAD / 2 and abs(p.y) < PAD / 2:
                top = max(top, p.z)
    for ob in bpy.data.objects:
        if ob.name.startswith(("RH_mast", "RH_head", "RH_lidar")):
            ob.hide_render = ob.hide_viewport = True
    coll = body.users_collection[0]
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(PAD, PAD, PAD_T), verts=bm.verts)
    me = bpy.data.meshes.new("drone_pad_standin")
    bm.to_mesh(me)
    bm.free()
    mat = bpy.data.materials.get("DR_graphite") or model.materials()["graphite"]
    me.materials.append(mat)
    pad = bpy.data.objects.new("drone_pad_standin", me)
    bev = pad.modifiers.new("bevel", "BEVEL")
    bev.width, bev.segments = 0.004, 3
    coll.objects.link(pad)
    pad.parent = body
    pad.location = (cx, 0.0, top + 0.004 + PAD_T / 2)
    dock = bpy.data.objects.new(name, None)
    dock.empty_display_type = "ARROWS"
    dock.empty_display_size = 0.1
    coll.objects.link(dock)
    dock.parent = body
    dock.location = (cx, 0.0, top + 0.004 + PAD_T)
    dock["standin"] = True
    print(f"[drone] stand-in dock on {body.name} at deck z {top:.3f}")
    return dock


# ---------------------------------------------------------------------------------------------
# The dock's world track, read from the robot's keys (no depsgraph: the grass would evaluate)


def _basis_at(ob: bpy.types.Object, frame: float) -> Matrix:
    loc = Vector(ob.location)
    rot_e = Euler(ob.rotation_euler, ob.rotation_euler.order)
    rot_q = Quaternion(ob.rotation_quaternion)
    scale = Vector(ob.scale)
    ad = ob.animation_data
    if ad and ad.action:
        for fc in ad.action.fcurves:
            v = fc.evaluate(frame)
            if fc.data_path == "location":
                loc[fc.array_index] = v
            elif fc.data_path == "rotation_euler":
                rot_e[fc.array_index] = v
            elif fc.data_path == "rotation_quaternion":
                rot_q[fc.array_index] = v
            elif fc.data_path == "scale":
                scale[fc.array_index] = v
    rot = (
        rot_q.normalized().to_matrix()
        if ob.rotation_mode == "QUATERNION"
        else rot_e.to_matrix()
    )
    return Matrix.LocRotScale(loc, rot, scale)


def _plain_chain(ob: bpy.types.Object) -> bool:
    while ob is not None:
        if (
            ob.constraints
            or ob.parent_type != "OBJECT"
            or ob.rotation_mode == "AXIS_ANGLE"
        ):
            return False
        if ob.animation_data and (
            ob.animation_data.drivers or ob.animation_data.nla_tracks
        ):
            return False
        ob = ob.parent
    return True


def world_at(ob: bpy.types.Object, frame: float) -> Matrix:
    m = _basis_at(ob, frame)
    if ob.parent is None:
        return m
    return world_at(ob.parent, frame) @ ob.matrix_parent_inverse @ m


def dock_track(scene, dock: bpy.types.Object, frames) -> tuple[np.ndarray, np.ndarray]:
    """(N, 3) positions and (N, 3, 3) rotations of the dock at each frame."""
    mats = []
    if _plain_chain(dock):
        mats = [world_at(dock, f) for f in frames]
    else:
        # Constraints, bones or drivers: let Blender evaluate, with node modifiers (the grass)
        # switched off so each frame is cheap.
        off = [
            m
            for o in scene.objects
            for m in o.modifiers
            if m.type == "NODES" and m.show_viewport
        ]
        for m in off:
            m.show_viewport = False
        for f in frames:
            scene.frame_set(int(f))
            mats.append(dock.matrix_world.copy())
        for m in off:
            m.show_viewport = True
    pos = np.array([list(m.to_translation()) for m in mats])
    rot = np.array([[list(r) for r in m.to_3x3().normalized()] for m in mats])
    return pos, rot


# ---------------------------------------------------------------------------------------------
# Keys


def _key_flight(d: model.Drone, fl: flight.Flight, props: str) -> None:
    root = d.root
    root.rotation_mode = "QUATERNION"
    for i, f in enumerate(fl.frames):
        f = int(f)
        root.location = fl.pos[i]
        root.rotation_quaternion = fl.quat[i]
        root.keyframe_insert("location", frame=f)
        root.keyframe_insert("rotation_quaternion", frame=f)
        for p in d.props:
            p.rotation_euler = (
                0.0,
                0.0,
                p["spin"] * fl.angle[i] + p["spin"] * 0.7 * d.props.index(p),
            )
            p.keyframe_insert("rotation_euler", index=2, frame=f)
        # The blur disc fades in over the blades as they spin up (layered), or replaces them
        # once they are fast ("disc"); "blades" leaves the shutter alone to blur them.
        blur = (
            float(flight.smoothstep(1500.0, 4500.0, fl.rpm[i]))
            if props != "blades"
            else 0.0
        )
        for p, disc in zip(d.props, d.discs):
            disc["blur"] = blur
            disc.keyframe_insert('["blur"]', frame=f)
            if props == "disc":
                for o in p.children:
                    o.hide_render = blur > 0.5
                    o.keyframe_insert("hide_render", frame=f)
        # Anti-collision strobe: a double flash once a second while the props turn.
        if d.strobe is not None:
            on = fl.rpm[i] > 0 and (f % 24) in (0, 3)
            em = d.strobe.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
            em.default_value = 40.0 if on else 0.0
            em.keyframe_insert("default_value", frame=f)
    # Gimbal: level-ish on the dock, looking down over the field in flight.
    g = d.gimbal
    for i, f in enumerate(fl.frames):
        tilt = 25.0 + 30.0 * float(flight.smoothstep(1.0, 6.0, fl.above_dock[i]))
        g.rotation_euler = (0.0, math.radians(tilt), 0.0)
        g.keyframe_insert("rotation_euler", index=1, frame=int(f))
    for ob in [root, *root.children_recursive]:
        ad = ob.animation_data
        if ad and ad.action:
            for fc in ad.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = (
                        "CONSTANT" if fc.data_path.startswith("hide") else "LINEAR"
                    )
    for kp in d.strobe.node_tree.animation_data.action.fcurves[0].keyframe_points:
        kp.interpolation = "CONSTANT"


def build_drone(
    scene,
    dock_name: str = DOCK,
    launch_frame: int = LAUNCH,
    land_frame: int = LAND,
    path=None,
    ground=None,
    grass: bpy.types.Object | None = None,
    props: str = "layered",
    name: str = "drone",
) -> bpy.types.Object:
    """Build the drone on `dock_name` and key its sortie. Returns the drone's root object.

    path: world waypoints (x, y, z) between lift-off and the final approach; default a scanning
    weave 12 m up from the launch dock to the landing dock (flight.overwatch).
    ground: (x, y) -> terrain height (arrays), to gate the wash; default the dock's height
    less 0.3 m. grass: the grass object, to add the downwash to.
    props: "layered" (real blades turning at their rpm, blurred by the shutter, under a faint
    blur disc that fades in with the rpm: how footage at 1/48 s reads), "blades" or "disc".
    """
    dock = ensure_dock(scene, dock_name)
    coll = bpy.data.collections.get("drone") or bpy.data.collections.new("drone")
    if coll.name not in scene.collection.children:
        scene.collection.children.link(coll)
    frames = np.arange(scene.frame_start, scene.frame_end + 1)
    dpos, drot = dock_track(scene, dock, frames)
    if path is None:
        path = flight.overwatch(
            dpos[launch_frame - frames[0]], dpos[land_frame - frames[0]]
        )
    fl = flight.plan(
        frames, dpos, drot, launch_frame, land_frame, path, fps=scene.render.fps
    )
    d = model.build_model(coll, name)
    _key_flight(d, fl, props)
    d.root["drone_marks"] = {k: int(v) for k, v in fl.marks.items()}
    d.root["drone_dock"] = dock.name
    if ground is None:
        g = fl.pos[:, 2] * 0 + (dpos[:, 2] - 0.3)
    else:
        g = np.asarray(ground(fl.pos[:, 0], fl.pos[:, 1]), dtype=float)
    # Wash keyed only where it can show: the frames the drone is low.
    height = fl.pos[:, 2] - g
    if grass is not None:
        downwash.attach(grass, d.root)
        downwash.key_thrust(
            grass, frames, np.where(height < spec.WASH_NONE + 0.5, fl.thrust, 0.0)
        )
    camera.build(scene, frames, dpos, drot, fl.pos, ref=fl.at(fl.marks["lift"]))
    print(
        f"[drone] {name} on {dock.name}: marks {fl.marks}, max height {fl.above_dock.max():.1f} m"
    )
    return d.root
