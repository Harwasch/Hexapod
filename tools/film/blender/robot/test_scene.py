"""The robot's tests: build, measure foot drift, render look-dev and motion tests.

    blender -b --python tools/film/blender/robot/test_scene.py -- [OUT_DIR] [--quick] [--no-render]

1. Synthetic slope: a bumpy 8 % hill, a walk with a turn and one slow pull, with the gait
   solved here from the root path alone (the fallback when a timeline has no feet).
2. Film timeline (tools/film/timeline/out): the chase, walking and two pulls, through
   build_robot exactly as scene.py calls it.
For both, every planted foot's contact point is read back from Blender's evaluated scene
and its drift within each stance is measured, and the two arms' meshes are checked for
contact with each other, the legs and the body (`clearance`). Results go to OUT_DIR/drift.json; renders,
contact sheets and review clips beside it. Fixed seeds and inputs: reruns match.
"""

from __future__ import annotations

import json
import math
import os
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from robot import build, gait, lookdev, motion, spec, stage
from robot import kinematics as K

REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
TIMELINE = os.path.join(REPO, "tools/film/timeline/out/timeline.json")
WORLD = os.path.join(REPO, "tools/film/timeline/out/world.json")
CHASE = range(110, 245)  # walking, pull 0 (162-187), walking, pull 1 (208-233)
WINDOW = range(150, 241)  # the rendered walk-and-pull test
GAIT_SHEET = range(124, 156, 2)


def hill(x: float, y: float) -> float:
    return 0.08 * x + 0.03 * y + 0.03 * math.sin(1.7 * x) * math.cos(1.1 * y)


# ---------------------------------------------------------------------------------------------
# Synthetic timeline


def synthetic(terrain: motion.Terrain) -> tuple[dict, dict]:
    """A stand, a 4 s walk with a gentle turn, a stop and one 2.5 s pull, at 24 fps."""
    frames = []
    walk0, walk1, pull0, pull1, end = 12, 108, 112, 172, 184
    x = y = 0.0
    heading = 0.0
    for f in range(end):
        if walk0 <= f < walk1:
            u = (f - walk0) / (walk1 - walk0)
            v = 0.42 * math.sin(math.pi * u) ** 0.6  # m/s, easing in and out
            heading = 0.35 * (0.5 - 0.5 * math.cos(math.pi * u))
            x += v / 24 * math.cos(heading)
            y += v / 24 * math.sin(heading)
        frames.append({"f": f, "t": f / 24, "robot": {
            "root": [x, y, terrain.height(x, y)], "heading": heading, "pull": None}})
    gait.synth_feet(frames, terrain)
    # The plant: ahead and a little right of the stopped robot.
    c, s = math.cos(heading), math.sin(heading)
    px, py = x + 0.66 * c + 0.12 * s, y + 0.66 * s - 0.12 * c
    plant = {"id": 0, "pos": [px, py, terrain.height(px, py)], "scale": 0.45}
    marks = {k: pull0 + v * (pull1 - pull0) for k, v in motion.P.items()}
    for f in range(pull0, pull1):
        ph = (f - pull0) / (pull1 - pull0)
        r = frames[f]["robot"]
        r["pull"] = {"plant": 0, "phase": ph}
        # Lean in over the plant and back out as the root gives (feet stay planted).
        k = K.smooth(0, motion.P["lean"], ph) - K.smooth(motion.P["strain"], motion.P["back"], ph)
        dz = (-0.03 * K.smooth(0, motion.P["lean"], ph)
              + 0.05 * K.smooth(motion.P["strain"], motion.P["up"], ph)
              - 0.02 * K.smooth(motion.P["up"], motion.P["back"], ph))
        b = r["body"]
        b["pos"] = [b["pos"][0] + 0.07 * k * c, b["pos"][1] + 0.07 * k * s, b["pos"][2] + dz]
    tl = {"fps": 24, "frames": frames,
          "pulls": [{"plant": 0, "reachStart": pull0, "grip": marks["grip"],
                     "lift": marks["lifted"], "drop": marks["release"], "end": pull1,
                     "marks": marks}]}
    return tl, {"broom": [plant]}


# ---------------------------------------------------------------------------------------------
# Measurement


def measure(scene, frames, prefix: str = "RH_leg") -> dict:
    """Contact-point drift of every planted foot within each stance, from the evaluated
    scene. A stance is a run of consecutive frames planted on one hold."""
    root = bpy.data.objects["Rangehand"]
    pads = [bpy.data.objects[f"{prefix}{i}_foot"] for i in range(6)]
    planted = json.loads(root["rh_planted"])
    holds = json.loads(root["rh_holds"])
    start = json.loads(root["rh_first"])
    runs: dict = {}
    worst = 0.0
    worst_at = None
    contacts = {}
    for n, f in enumerate(frames):
        scene.frame_set(f)
        for i in range(6):
            p = pads[i].matrix_world @ Vector((0.0, 0.0, -spec.FOOT_R))
            contacts[(f, i)] = p
            j = f - start
            if not planted[j][i]:
                runs.pop(i, None)
                continue
            key = runs.get(i)
            if key is None or key[0] != holds[j][i] or key[2] != f - 1:
                runs[i] = [holds[j][i], p.copy(), f]
                continue
            key[2] = f
            d = (p - key[1]).length
            if d > worst:
                worst, worst_at = d, (f, i)
    stances = len({(i, holds[f - start][i]) for f in frames for i in range(6)
                   if planted[f - start][i]})
    return {"max_drift_mm": round(worst * 1000, 4), "worst_frame_leg": worst_at,
            "frames": len(frames), "stances": stances, "contacts": contacts}


def _meshes_under(obj) -> list:
    return [o for o in [obj, *obj.children_recursive] if o.type == "MESH" and not o.hide_render]


def _bvh(objs, dg) -> BVHTree:
    verts, polys = [], []
    for o in objs:
        ev = o.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ev.matrix_world
        base = len(verts)
        verts.extend(mw @ v.co for v in me.vertices)
        polys.extend([base + i for i in p.vertices] for p in me.polygons)
        ev.to_mesh_clear()
    return BVHTree.FromPolygons(verts, polys)


def clearance(scene, frames, step: int = 1) -> dict:
    """Frames where an arm's meshes touch the other arm, a leg or the body shell/hopper
    (evaluated geometry, every frame; the turret's own pedestal is part of the body, so it is skipped)."""
    o = bpy.data.objects
    arms = {"arm_l": _meshes_under(o["RH_arm_l_yaw"]), "arm_r": _meshes_under(o["RH_arm_r_yaw"])}
    legs = [m for i in range(6) for m in _meshes_under(o[f"RH_leg{i}_coxa"])]
    body = [o[n] for n in ("RH_shell", "RH_hopper", "RH_bin_lid_plate") if n in o]
    hits: dict = {}
    for f in list(frames)[::step]:
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        t = {k: _bvh(v, dg) for k, v in arms.items()}
        t["legs"], t["body"] = _bvh(legs, dg), _bvh(body, dg)
        for a, b in (("arm_l", "arm_r"), ("arm_l", "legs"), ("arm_r", "legs"),
                     ("arm_l", "body"), ("arm_r", "body")):
            if t[a].overlap(t[b]):
                hits.setdefault(f"{a}-{b}", []).append(f)
    return {"checked_frames": len(list(frames)[::step]), "contacts": hits}


def pose_arms_check(scene, root, frames) -> dict:
    """build.pose_arms puts each grasp point on its world target (mid-run, fully blended):
    the left gripper on a point ahead and left of the body, the right one on its mirror."""
    body = bpy.data.objects[root["rangehand_body"]]
    f_mid = frames[len(frames) // 2]
    scene.frame_set(f_mid)
    mw = body.matrix_world.copy()
    targets = [mw @ Vector((0.62, s * 0.1, -0.12)) for s in (1, -1)]
    build.pose_arms(root, frames, left=lambda f: {"pos": targets[0], "grip": 1.0},
                    right=lambda f: tuple(targets[1]))
    scene.frame_set(f_mid)
    grasps = [bpy.data.objects[n] for n in json.loads(root["rangehand_grasps"])]
    err = [(g.matrix_world.translation - t).length for g, t in zip(grasps, targets, strict=True)]
    return {"frame": f_mid, "grasp_error_mm": [round(e * 1000, 3) for e in err]}


def swing_apex(poses: list[motion.Pose], terrain: motion.Terrain) -> dict:
    """Highest point of each swing above the ground under it (the grass clearance)."""
    apex = []
    low = []
    cur = [None] * 6
    for p in poses:
        for i in range(6):
            if p.planted[i]:
                if cur[i] is not None:
                    apex.append(cur[i])
                    if cur[i] < 0.06:
                        low.append((p.frame, i, round(cur[i] * 1000, 1)))
                cur[i] = None
            else:
                a = p.ankles[i]
                h = a.z - spec.FOOT_R - terrain.height(a.x, a.y)
                cur[i] = h if cur[i] is None else max(cur[i], h)
    if not apex:
        return {"swings": 0}
    return {"swings": len(apex), "apex_min_mm": round(min(apex) * 1000, 1),
            "apex_max_mm": round(max(apex) * 1000, 1), "low_swings_end_frame_leg_mm": low}


def record(root, poses: list[motion.Pose]) -> None:
    root["rh_first"] = json.dumps(poses[0].frame)
    root["rh_planted"] = json.dumps([p.planted for p in poses])
    root["rh_holds"] = json.dumps([p.holds for p in poses])


def reach_misses(poses) -> int:
    n = 0
    for p in poses:
        inv = p.body.inverted()
        for i in range(6):
            if p.planted[i]:
                q = inv @ p.ankles[i]
                if not K.leg_ik(i, (q.x, q.y, q.z))[3]:
                    n += 1
    return n


# ---------------------------------------------------------------------------------------------
# Scenes


def stand_in_broom(coll, b: dict, name: str):
    """A labelled stand-in shrub (the world agent owns the real broom)."""
    s = b.get("scale", 0.45) * 2.0
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1.0)
    crown = bpy.context.active_object
    crown.name = f"standin_{name}"
    crown.scale = (0.13 * s, 0.13 * s, 0.2 * s)
    crown.location = Vector(b["pos"]) + Vector((0, 0, 0.09 + 0.2 * s))
    mat = bpy.data.materials.get("standin_broom") or build._flat("standin_broom", (0.12, 0.2, 0.04))
    crown.data.materials.append(mat)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.009, depth=0.12 + 0.2 * s)
    stem = bpy.context.active_object
    stem.data.materials.append(bpy.data.materials.get("RH_rubber"))
    stem.location = Vector(b["pos"]) + Vector((0, 0, (0.12 + 0.2 * s) / 2 - 0.01))
    for o in (crown, stem):
        for c in list(o.users_collection):
            c.objects.unlink(o)
        coll.objects.link(o)
    stem.parent = crown
    stem.matrix_parent_inverse = crown.matrix_world.inverted()
    return crown


def follow_camera(scene, poses, dist=3.0, az=35.0, up=0.42, lens=40.0):
    cam = stage.camera(scene, "follow", (0, 0, 0), (1, 0, 0), lens)
    for p in poses:
        a = p.heading + math.radians(az)
        target = p.root + Vector((0, 0, 0.3))
        cam.location = p.root + Vector((dist * math.cos(a), dist * math.sin(a), up))
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        cam.keyframe_insert("location", frame=p.frame)
        cam.keyframe_insert("rotation_euler", frame=p.frame)
    return cam


def markers(scene, poses, frames, name="gait_markers"):
    """Red dots at every foothold used in `frames`, to show planted feet never leave them."""
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    mat = build._flat("RH_marker", (0.9, 0.05, 0.03))
    seen = set()
    for p in poses:
        if p.frame not in frames:
            continue
        for i in range(6):
            if p.planted[i] and (i, p.holds[i]) not in seen:
                seen.add((i, p.holds[i]))
                c = p.ankles[i] - p.normals[i] * spec.FOOT_R
                bpy.ops.mesh.primitive_cylinder_add(radius=0.034, depth=0.002, location=c)
                o = bpy.context.active_object
                o.rotation_euler = p.normals[i].to_track_quat("Z", "Y").to_euler()
                o.data.materials.append(mat)
                for cc in list(o.users_collection):
                    cc.objects.unlink(o)
                coll.objects.link(o)
    return coll


def render_frames(scene, cam, frames, out_dir: str, tag: str) -> list[str]:
    scene.camera = cam
    paths = []
    for f in frames:
        scene.frame_set(f)
        p = os.path.join(out_dir, f"{tag}_{f:04d}.png")
        scene.render.filepath = p
        bpy.ops.render.render(write_still=True)
        paths.append(p)
    return paths


def run_synthetic(out: str, samples: int, render: bool, step: int) -> dict:
    scene = stage.reset()
    stage.render_settings(scene, samples=samples)
    terrain = motion.Terrain(None, fn=hill)
    tl, world = synthetic(terrain)
    tpath = os.path.join(out, "synthetic_timeline.json")
    wpath = os.path.join(out, "synthetic_world.json")
    with open(tpath, "w") as f:
        json.dump(tl, f)
    with open(wpath, "w") as f:
        json.dump(world, f)
    root = build.build_robot(scene, tpath, wpath, terrain=terrain)
    poses = motion.solve(motion.load(tpath), world, terrain)
    record(root, poses)
    frames = [p.frame for p in poses]
    res = measure(scene, frames)
    res.pop("contacts")
    res["swing"] = swing_apex(poses, terrain)
    res["reach_misses"] = reach_misses(poses)
    res["clearance"] = clearance(scene, frames)
    if not render:
        res["pose_arms"] = pose_arms_check(scene, root, frames[20:44])
    if render:
        stage.sky(scene, 24, 140, strength=0.6, sun_strength=4.5, warm=0.3)
        stage.ground(scene, size=8, height=hill, res=160, center=(0.6, 0.0))
        coll = bpy.data.collections.new("standins")
        scene.collection.children.link(coll)
        plant = stand_in_broom(coll, world["broom"][0], "plant0")
        build.bake_carried(scene, root, plant, 0)
        cam = follow_camera(scene, poses, dist=2.6, az=-50, up=0.5)
        paths = render_frames(scene, cam, frames[::step], os.path.join(out, "synthetic"), "syn")
        stage.contact_sheet(paths[:: max(1, len(paths) // 12)][:12], 4,
                            os.path.join(out, "synthetic_sheet.png"))
        stage.encode_mp4(paths, os.path.join(out, "synthetic.mp4"), fps=24 // step)
    return res


def run_timeline(out: str, samples: int, render: bool, step: int) -> dict:
    scene = stage.reset()
    stage.render_settings(scene, samples=samples)
    tl = motion.load(TIMELINE)
    world = motion.load(WORLD)
    terrain = motion.Terrain(world)
    root = build.build_robot(scene, TIMELINE, WORLD, frames=CHASE)
    poses = motion.solve(tl, world, terrain, CHASE)
    record(root, poses)
    frames = [p.frame for p in poses]
    res = measure(scene, frames)
    res.pop("contacts")
    res["swing"] = swing_apex(poses, terrain)
    res["reach_misses"] = reach_misses(poses)
    res["clearance"] = clearance(scene, frames)
    if render:
        sun = tl["sun"]
        to = Vector(sun["toSun"])
        stage.sky(scene, sun["elevationDeg"], math.degrees(math.atan2(to.y, to.x)), strength=0.5,
                  sun_strength=4.5, warm=0.6)
        mid = poses[len(poses) // 2].root
        stage.ground(scene, size=16, height=terrain.height, res=200, center=(mid.x, mid.y))
        coll = bpy.data.collections.new("standins")
        scene.collection.children.link(coll)
        pulled = {q["plant"] for q in tl["pulls"]}
        for b in world["broom"]:
            if (Vector(b["pos"][:2]) - mid.xy).length < 7:
                o = stand_in_broom(coll, b, f"broom{b['id']}")
                if b["id"] in pulled:
                    build.bake_carried(scene, root, o, b["id"])
        win = [p for p in poses if p.frame in WINDOW]
        cam = follow_camera(scene, win, dist=3.0, az=40, up=0.45)
        paths = render_frames(scene, cam, [p.frame for p in win][::step],
                              os.path.join(out, "chase"), "chase")
        stage.contact_sheet(paths[:: max(1, len(paths) // 12)][:12], 4,
                            os.path.join(out, "chase_sheet.png"))
        stage.encode_mp4(paths, os.path.join(out, "chase.mp4"), fps=24 // step)
        # Gait sheet: a fixed side view over a walk, footholds marked in red.
        sheet = [p for p in poses if p.frame in GAIT_SHEET]
        markers(scene, poses, GAIT_SHEET)
        a = sheet[len(sheet) // 2]
        side = a.root + Vector((-0.6 * math.sin(a.heading), 0, 0))
        c = math.radians(-90) + a.heading
        side_cam = stage.camera(scene, "side",
                                a.root + Vector((2.4 * math.cos(c), 2.4 * math.sin(c), 0.35)),
                                side + Vector((0, 0, 0.12)), 35)
        gp = render_frames(scene, side_cam, list(GAIT_SHEET), os.path.join(out, "gait"), "gait")
        stage.contact_sheet(gp, 4, os.path.join(out, "gait_sheet.png"))
    return res


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    out = os.path.abspath(args[0] if args else os.path.expanduser("~/.cache/hex-film/robot-test"))
    os.makedirs(out, exist_ok=True)
    quick = "--quick" in flags
    samples = 12 if quick else 20
    step = 2 if quick else 1
    results = {}

    def save() -> None:
        with open(os.path.join(out, "drift.json"), "w") as f:
            json.dump(results, f, indent=1)

    # Measure everything first (fast), then render: the numbers never wait on the renders.
    for render in (False, True):
        if render and "--no-render" in flags:
            break
        results.setdefault("synthetic", {}).update(run_synthetic(out, samples, render, step * 4))
        if os.path.exists(TIMELINE) and os.path.exists(WORLD):
            results["timeline"] = run_timeline(out, samples, render, step * 2)
        else:
            results["timeline"] = "skipped: tools/film/timeline/out not found"
        save()
        if not render:
            print("RH-TEST", json.dumps(results))
    if "--no-render" not in flags:
        lookdev.turntable(out, samples + 4)
        lookdev.hero(out, samples + 12)
        lookdev.top(out, samples + 12)
    worst = max(r["max_drift_mm"] for r in results.values() if isinstance(r, dict))
    if worst > 2.0:
        print(f"RH-TEST FAIL: stance drift {worst} mm > 2 mm")
        sys.exit(1)
    touching = {k: r["clearance"]["contacts"] for k, r in results.items()
                if isinstance(r, dict) and r["clearance"]["contacts"]}
    if touching:
        print(f"RH-TEST FAIL: arm contact {touching}")
        sys.exit(1)
    api = results["synthetic"]["pose_arms"]["grasp_error_mm"]
    if max(api) > 1.0:
        print(f"RH-TEST FAIL: pose_arms misses its targets by {api} mm")
        sys.exit(1)
    print("RH-TEST PASS")


if __name__ == "__main__":
    main()
