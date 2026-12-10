"""build_robot: the Rangehand, modelled, rigged and animated from the film timeline.

    from robot import build_robot
    root = build_robot(scene, "tools/film/timeline/out/timeline.json",
                       "tools/film/timeline/out/world.json")

The root object carries custom properties for the scene assembly:
- `rangehand_pulls`: the timeline's pull events (JSON), and `rangehand_grasp`: the name of
  the empty between the finger pads; `bake_carried` uses both to move a plant with the hand.
"""

from __future__ import annotations

import json
import math

import bpy
from mathutils import Matrix, Vector

from . import materials, model, motion, rig, spec


def build_robot(scene, timeline_path, world_path, frames=None, name: str = "Rangehand",
                terrain: motion.Terrain | None = None):
    """Build the robot into `scene` and key it for every timeline frame (or `frames`, a
    range of global frames). Returns the root object."""
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    mats = materials.make_all()
    r = model.build_model(coll, mats, name)
    heap = _heap(r, coll)
    tl = motion.load(timeline_path)
    world = motion.load(world_path)
    if tl is None:
        return r.root
    terrain = terrain or motion.Terrain(world)
    poses = motion.solve(tl, world, terrain, frames)
    pulls = tl.get("pulls", [])
    for p in poses:
        apply_pose(r, p)
        rig.key_all(r, p.frame)
        dropped = sum(1 for q in pulls if q["drop"] + 3 <= p.frame)
        for k, c in enumerate(heap):
            c.hide_render = c.hide_viewport = k >= dropped
            c.keyframe_insert("hide_render", frame=p.frame)
            c.keyframe_insert("hide_viewport", frame=p.frame)
    _linear(r.root)
    r.root["rangehand_pulls"] = json.dumps(pulls)
    r.root["rangehand_grasp"] = r.grasp.name
    r.root["rangehand_body"] = r.body.name
    r.root["rangehand_foot_r"] = spec.FOOT_R
    scene.render.fps = tl.get("fps", 24)
    return r.root


def apply_pose(r: model.Rig, p: motion.Pose) -> None:
    root_mw = Matrix.Translation(p.root) @ Matrix.Rotation(p.heading, 4, "Z")
    r.root.location = p.root
    r.root.rotation_euler = (0.0, 0.0, p.heading)
    local = root_mw.inverted() @ p.body
    loc, quat, _ = local.decompose()
    r.body.location = loc
    r.body.rotation_euler = quat.to_euler("XYZ", r.body.rotation_euler)
    body_rot = p.body.to_3x3().normalized().to_4x4()
    inv = p.body.inverted()
    for i in range(6):
        q = inv @ p.ankles[i]
        yaw, lift, bend, _ = rig_ik(i, q)
        rig.set_leg(r, i, yaw, lift, bend, body_rot, rig.foot_world_rotation(p.heading, p.normals[i]))
    rig.set_arm(r, p.arm, p.grip)
    r.pan.rotation_euler = (0.0, 0.0, p.pan)
    r.tilt.rotation_euler = (0.0, p.tilt, 0.0)


def rig_ik(i: int, q: Vector):
    from .kinematics import leg_ik

    return leg_ik(i, (q.x, q.y, q.z))


def _linear(root) -> None:
    """Per-frame keys play back exactly; linear between them keeps motion-blur subframes
    from overshooting."""
    stack = [root]
    while stack:
        o = stack.pop()
        stack.extend(o.children)
        ad = o.animation_data
        if ad and ad.action:
            for fc in ad.action.fcurves:
                for kp in fc.keyframe_points:
                    if fc.data_path.startswith("hide"):
                        kp.interpolation = "CONSTANT"
                    else:
                        kp.interpolation = "LINEAR"


def _heap(r: model.Rig, coll) -> list:
    """Cut broom piling up in the bin: clumps shown one by one as plants drop in."""
    leaf = bpy.data.materials.get("RH_broom_leaf") or _flat("RH_broom_leaf", (0.13, 0.2, 0.05))
    bloom = bpy.data.materials.get("RH_broom_bloom") or _flat("RH_broom_bloom", (0.75, 0.55, 0.05))
    out = []
    for i in range(8):
        a = i * 2.4
        rr = 0.02 + (i % 4) * 0.02
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.03)
        c = bpy.context.active_object
        for cl in list(c.users_collection):
            cl.objects.unlink(c)
        coll.objects.link(c)
        c.name = f"RH_heap_{i}"
        c.data.materials.append(bloom if i % 3 == 2 else leaf)
        c.parent = r.body
        c.location = (spec.BIN_X + math.cos(a) * rr, math.sin(a) * rr * 1.2,
                      spec.BIN_FLOOR + 0.02 + (i // 4) * 0.02)
        c.scale = (1.3 + (i % 3) * 0.3, 1 + (i % 2) * 0.4, 0.55)
        c.rotation_euler = (i, i * 0.7, 0)
        out.append(c)
    return out


def _flat(name, rgb):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1.0)
    b.inputs["Roughness"].default_value = 0.85
    return m


def bake_carried(scene, root, plant, plant_id: int, fall_frames: int = 3) -> bool:
    """Key `plant` (an unparented world object at its broom position) through its pull: still
    while the root holds, then carried by the hand from `strain` to `release`, a short drop
    into the bin, then hidden (the bin's heap takes over). Returns False if no such pull."""
    pulls = json.loads(root.get("rangehand_pulls", "[]"))
    ev = next((p for p in pulls if p["plant"] == plant_id), None)
    if ev is None:
        return False
    grasp = bpy.data.objects[root["rangehand_grasp"]]
    marks = ev["marks"]
    f_closed = round(marks["closed"])
    f_strain = math.ceil(marks["strain"])
    f_rel = math.floor(marks["release"])
    base = plant.matrix_world.copy()
    scene.frame_set(f_closed)
    off = grasp.matrix_world.inverted() @ base
    plant.keyframe_insert("location", frame=f_strain - 1)
    plant.keyframe_insert("rotation_euler", frame=f_strain - 1)
    last = base
    for f in range(f_strain, f_rel + 1):
        scene.frame_set(f)
        last = grasp.matrix_world @ off
        _key_world(plant, last, f)
    for k in range(1, fall_frames + 1):
        m = Matrix.Translation((0, 0, -0.06 * k * k)) @ last
        _key_world(plant, m, f_rel + k)
    # Hide the plant and everything parented to it once it is in the bin.
    for o in [plant, *plant.children_recursive]:
        o.hide_render = o.hide_viewport = False
        o.keyframe_insert("hide_render", frame=f_rel + fall_frames)
        o.keyframe_insert("hide_viewport", frame=f_rel + fall_frames)
        o.hide_render = o.hide_viewport = True
        o.keyframe_insert("hide_render", frame=f_rel + fall_frames + 1)
        o.keyframe_insert("hide_viewport", frame=f_rel + fall_frames + 1)
        for fc in o.animation_data.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT" if fc.data_path.startswith("hide") else "LINEAR"
    return True


def _key_world(obj, m: Matrix, frame: int) -> None:
    loc, quat, _ = m.decompose()
    obj.location = loc
    obj.rotation_euler = quat.to_euler("XYZ", obj.rotation_euler)
    obj.keyframe_insert("location", frame=frame)
    obj.keyframe_insert("rotation_euler", frame=frame)
