"""build_robot: the Rangehand, modelled, rigged and animated from the film timeline.

    from robot import build_robot
    root = build_robot(scene, "tools/film/timeline/out/timeline.json",
                       "tools/film/timeline/out/world.json", dock=True)

Empties other agents attach to (all parented to the body, +Z up in the body frame):
- `drone_dock`: centre of the landing pad's surface, on the robot built with `dock=True`.
- `bin_mouth`: centre of the rear hopper's opening.
- `RH_grasp_l` / `RH_grasp_r`: the point between each gripper's finger pads.

`pose_arms` keys both grippers onto world targets over a frame range (an urban litter shot).

The root object carries custom properties for the scene assembly:
- `rangehand_pulls`: the timeline's pull events (JSON), each with `arm`, the pulling arm;
- `rangehand_grasps`: the grasp empties' names, left then right (`rangehand_grasp` is the
  left's, for older callers); `bake_carried` uses these to move a plant with the hand;
- `rangehand_arms`: each arm's pivot names, for `pose_arms`.
"""

from __future__ import annotations

import json
import math

import bpy
from mathutils import Euler, Matrix, Vector

from . import kinematics as K
from . import materials, model, motion, rig, spec

LID_OPEN = -1.95  # lid flap angle when open (radians about its hinge; flipped up and back)


def build_robot(scene, timeline_path, world_path, frames=None, name: str = "Rangehand",
                terrain: motion.Terrain | None = None, dock: bool = True):
    """Build the robot into `scene` and key it for every timeline frame (or `frames`, a
    range of global frames). `dock`: this robot carries the drone (landing pad and the
    `drone_dock` empty); one per film. Returns the root object."""
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    mats = materials.make_all()
    r = model.build_model(coll, mats, name, dock=dock)
    _store_names(r)
    heap = _heap(r, coll)
    tl = motion.load(timeline_path)
    world = motion.load(world_path)
    if tl is None:
        return r.root
    terrain = terrain or motion.Terrain(world)
    poses = motion.solve(tl, world, terrain, frames)
    pulls = [dict(q) for q in tl.get("pulls", [])]
    by_plant = {}
    for p in poses:
        if p.pull is not None and p.puller is not None:
            by_plant.setdefault(p.pull["plant"], p.puller)
    for q in pulls:
        q["arm"] = by_plant.get(q["plant"], 0)
    for p in poses:
        apply_pose(r, p)
        r.bin_lid.rotation_euler = (0.0, lid_angle(pulls, p.frame), 0.0)
        rig.key_all(r, p.frame)
        dropped = sum(1 for q in pulls if q["drop"] + 3 <= p.frame)
        for k, c in enumerate(heap):
            c.hide_render = c.hide_viewport = k >= dropped
            c.keyframe_insert("hide_render", frame=p.frame)
            c.keyframe_insert("hide_viewport", frame=p.frame)
    _linear(r.root)
    r.root["rangehand_pulls"] = json.dumps(pulls)
    r.root["rangehand_body"] = r.body.name
    r.root["rangehand_bin_mouth"] = r.bin_mouth.name
    r.root["rangehand_foot_r"] = spec.FOOT_R
    scene.render.fps = tl.get("fps", 24)
    return r.root


def lid_angle(pulls, frame: float) -> float:
    """The hopper lid opens as the carrying arm heads for it and shuts after the drop."""
    a = 0.0
    for q in pulls:
        m = q.get("marks", {})
        if "up" not in m or "open" not in m:
            continue
        a = min(a, LID_OPEN * K.smooth(m["up"], m["up"] + 8, frame)
                * (1 - K.smooth(m["open"] + 3, m["open"] + 13, frame)))
    return a


def _store_names(r: model.Rig) -> None:
    r.root["rangehand_grasps"] = json.dumps([a.grasp.name for a in r.arms])
    r.root["rangehand_grasp"] = r.arms[0].grasp.name
    r.root["rangehand_arms"] = json.dumps([
        {"yaw": a.yaw.name, "shoulder": a.shoulder.name, "elbow": a.elbow.name,
         "wrist": a.wrist.name, "roll": a.roll.name, "fingers": [f.name for f in a.fingers],
         "grasp": a.grasp.name, "side": a.side} for a in r.arms])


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
    for arm, a, g, ro in zip(r.arms, p.arms, p.grips, p.rolls, strict=True):
        rig.set_arm(arm, a, g, ro)


def rig_ik(i: int, q: Vector):
    from .kinematics import leg_ik

    return leg_ik(i, (q.x, q.y, q.z))


# ---------------------------------------------------------------------------------------------
# Posing the arms from outside (other shots)


def _arms_of(root) -> list[model.Arm]:
    out = []
    for d in json.loads(root["rangehand_arms"]):
        o = bpy.data.objects
        out.append(model.Arm(side=d["side"], yaw=o[d["yaw"]], shoulder=o[d["shoulder"]],
                             elbow=o[d["elbow"]], wrist=o[d["wrist"]], roll=o[d["roll"]],
                             fingers=[o[n] for n in d["fingers"]], grasp=o[d["grasp"]]))
    return out


def _fc(obj, path: str, index: int, frame: float, default: float) -> float:
    ad = obj.animation_data
    if ad and ad.action:
        fc = ad.action.fcurves.find(path, index=index)
        if fc is not None:
            return fc.evaluate(frame)
    return default


def _local_at(obj, frame: float) -> Matrix:
    """An object's own keyed transform (location, XYZ euler) at `frame`, no scene update."""
    loc = Vector([_fc(obj, "location", i, frame, obj.location[i]) for i in range(3)])
    rot = Euler([_fc(obj, "rotation_euler", i, frame, obj.rotation_euler[i]) for i in range(3)])
    return Matrix.Translation(loc) @ rot.to_matrix().to_4x4()


def body_at(root, frame: float) -> Matrix:
    """The body's world matrix at `frame`, read from the root's and body's keys."""
    return world_at(bpy.data.objects[root["rangehand_body"]], frame)


def _keyed_arm(arm: model.Arm, frame: float) -> tuple[K.ArmPose, float]:
    pose = K.ArmPose(_fc(arm.yaw, "rotation_euler", 2, frame, 0.0),
                     -_fc(arm.shoulder, "rotation_euler", 1, frame, 0.0),
                     _fc(arm.elbow, "rotation_euler", 1, frame, 0.0),
                     -_fc(arm.wrist, "rotation_euler", 1, frame, 0.0))
    half = abs(_fc(arm.fingers[0], "location", 1, frame, 0.028))
    return pose, (0.028 - half) / (0.028 - 0.0075)


def pose_arms(root, frames, left=None, right=None, blend: int = 8) -> None:
    """Key both grippers onto world targets over `frames` (an iterable of whole frames).

    `left` and `right` are callables `fn(frame)` returning the arm's target that frame:
    - a world point (x, y, z) for the grasp point (between the finger pads), or
    - a dict {"pos": (x, y, z), "grip": 0..1 (0 open, 1 closed; default 0),
              "tilt": radians off plumb in the arm's plane (default 0: tool straight down;
              positive leans the fingertips away from the turret), "roll": radians}, or
    - None: leave that arm's existing keys alone this frame.
    Pass None for an arm to leave it entirely alone. The robot's own keys (its folded rest
    or the pull) blend into the targets over `blend` frames at each end of the run, so call
    with a range a little wider than the action. Targets must lie within reach: the grasp
    point at most about 0.7 m from the arm's turret (spec.turret(k), body frame), the
    turrets sit at the front corners of the deck. The IK runs with kinematics.arm_ik against
    the body pose keyed at each frame, so call this after build_robot. Example:

        pose_arms(root, range(300, 360),
                  left=lambda f: {"pos": can_at(f), "grip": grip_curve(f)},
                  right=None)
    """
    arms = _arms_of(root)
    frames = list(frames)
    if not frames:
        return
    f0, f1 = frames[0], frames[-1]
    for k, fn in enumerate((left, right)):
        if fn is None:
            continue
        arm = arms[k]
        for f in frames:
            t = fn(f)
            if t is None:
                continue
            if not isinstance(t, dict):
                t = {"pos": t}
            body = body_at(root, f)
            rot = body.to_3x3().normalized()
            plumb = tuple(rot.inverted() @ Vector((0, 0, -1)))
            tur = Vector(spec.turret(k))
            local = body.inverted() @ Vector(t["pos"]) - tur
            way = motion._cyl(local, spec.arm_off(k))
            ik = motion.goal_pose(k, motion.ArmGoal(way, t.get("tilt", 0.0)), plumb)
            grip = t.get("grip", 0.0)
            roll = t.get("roll", 0.0)
            w = min(1.0, K.ease((f - f0 + 1) / max(1, blend)), K.ease((f1 - f + 1) / max(1, blend)))
            if w < 1.0:
                prev, pg = _keyed_arm(arm, f)
                yaw = prev.yaw + (motion._near(prev.yaw, ik.yaw) - prev.yaw) * w
                ik = K.ArmPose(yaw, K.lerp(prev.elevation, ik.elevation, w),
                               K.lerp(prev.bend, ik.bend, w), K.lerp(prev.pitch, ik.pitch, w))
                grip = K.lerp(pg, grip, w)
                roll = K.lerp(_fc(arm.roll, "rotation_euler", 0, f, 0.0), roll, w)
            arm.yaw.rotation_euler.z = _fc(arm.yaw, "rotation_euler", 2, f - 1, ik.yaw)
            rig.set_arm(arm, ik, grip, roll)
            rig.key_arm(arm, f)
    _linear(root)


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
    """Cut broom piling up in the rear hopper: clumps shown one by one as plants drop in."""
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
        c.location = (spec.BIN_X + math.cos(a) * rr * 0.4, math.sin(a) * rr * 0.8,
                      spec.BIN_FLOOR + 0.025 + (i // 4) * 0.02)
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


def world_at(obj, frame: float) -> Matrix:
    """An object's world matrix at `frame` from its own and its parents' keys, without a scene
    update (a frame_set re-evaluates the whole film scene, grass and all)."""
    m = _local_at(obj, frame) @ Matrix.Diagonal((*obj.scale, 1.0))
    if obj.parent is None:
        return m
    return world_at(obj.parent, frame) @ obj.matrix_parent_inverse @ m


def bake_carried(scene, root, plant, plant_id: int, fall_frames: int = 3) -> bool:
    """Key `plant` (an unparented world object at its broom position) through its pull: still
    while the root holds, then carried by the pulling hand from `strain` to `release`, a short
    drop through the hopper's mouth, then hidden (the hopper's heap takes over). Any
    visibility keys the plant already has (the world's own "pulled" hook) are replaced.
    Returns False if no such pull."""
    pulls = json.loads(root.get("rangehand_pulls", "[]"))
    ev = next((p for p in pulls if p["plant"] == plant_id), None)
    if ev is None:
        return False
    grasps = json.loads(root.get("rangehand_grasps", "[]")) or [root["rangehand_grasp"]]
    grasp = bpy.data.objects[grasps[min(ev.get("arm", 0), len(grasps) - 1)]]
    mouth = bpy.data.objects.get(root.get("rangehand_bin_mouth", ""))
    marks = ev["marks"]
    f_closed = round(marks["closed"])
    f_strain = math.ceil(marks["strain"])
    f_rel = math.floor(marks["release"])
    f_strain = min(f_strain, f_rel)
    base = plant.matrix_world.copy()
    off = world_at(grasp, f_closed).inverted() @ base
    for o in [plant, *plant.children_recursive]:
        ad = o.animation_data
        if ad and ad.action:
            for fc in [fc for fc in ad.action.fcurves if fc.data_path.startswith("hide")]:
                ad.action.fcurves.remove(fc)
        o.hide_render = o.hide_viewport = False
    _key_world(plant, base, f_strain - 1)
    last = base
    for f in range(f_strain, f_rel + 1):
        last = world_at(grasp, f) @ off
        _key_world(plant, last, f)
    for k in range(1, fall_frames + 1):
        if mouth is not None:
            # Root first into the hopper: slide the plant's base down to the mouth and below.
            goal = world_at(mouth, f_rel + k).translation + Vector((0, 0, -0.04 * k))
            u = k / fall_frames
            m = Matrix.Translation((goal - last.translation) * u) @ last
        else:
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
