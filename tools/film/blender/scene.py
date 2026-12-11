"""Assemble the hillside film scene: world + robot + the two keyframed cameras, saved as one .blend.

    blender -b --python tools/film/blender/scene.py -- --out ~/.cache/hex-film/blend/hillside.blend

Reads tools/film/timeline/out/{world,timeline}.json (a stand-in when they do not exist yet) and the
CC0 assets in ~/.cache/hex-film/assets (fetch_assets.py fetches them first if any is missing).
Images are packed into the .blend, so the Modal job can upload the one file.
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Quaternion, Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "render"))

import settings as render_settings
import shutter
from drone import build_drone
from world import (
    build_world,
    fetch_assets,
    grass,
    load_timeline,
    load_world,
    lod,
    props,
    sky,
)
from world.data import OUT
from world.nodes import collection
from world.standin import smooth

CHASE_FSTOP = 4.0

# The wide shots as a real drone shoots them (a DJI-class camera, 24 mm full-frame equivalent at
# its widest): 28 mm full-frame equivalent, measured on the frame's long side (36 mm). The timeline
# opens at about 55 mm (a 21-degree vertical fov), a telephoto's flattened, sky-less view that
# read as a model; the overview already sits at 30-33 mm and is left alone.
DRONE_MM = 28.0
DRONE_FOV = {
    "wide": 2 * math.degrees(math.atan(36 / 2 / DRONE_MM * 9 / 16)),  # 39.7 vertical
    "tall": 2
    * math.degrees(math.atan(36 / 2 / DRONE_MM)),  # 65.5 vertical (long side up)
}
LENS_CHAPTERS = ("opening", "descent")
# Height above ground (m) over which the drone look (lens above, grade below) fades in; under it
# the camera is the chase's, which stays exactly as it was.
DRONE_AGL = (5.0, 55.0)
GRADE_CHAPTERS = ("opening", "descent", "overview", "map", "end")
OVERRIDES = "camera-overrides.json"
DEFAULT_ASSETS = fetch_assets.DEFAULT_CACHE


def args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="scene.py")
    p.add_argument(
        "--out", type=Path, default=Path.home() / ".cache/hex-film/blend/hillside.blend"
    )
    p.add_argument(
        "--world", type=Path, default=None, help="world.json (default timeline/out)"
    )
    p.add_argument(
        "--timeline",
        type=Path,
        default=None,
        help="timeline.json (default timeline/out)",
    )
    p.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    p.add_argument(
        "--no-haze", action="store_true", help="skip the aerial perspective (debug)"
    )
    p.add_argument(
        "--lod-step",
        type=int,
        default=2,
        help="sample every n-th frame's cameras for grass LOD",
    )
    p.add_argument(
        "--no-pack",
        action="store_true",
        help="keep image paths relative instead of packing",
    )
    return p.parse_args(argv)


def reset_scene() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "hillside"
    scene.unit_settings.system = "METRIC"
    return scene


def _track(pos: Vector, look: Vector) -> Quaternion:
    return (look - pos).to_track_quat("-Z", "Y")


def drone_weights(world, tl) -> list[dict]:
    """Per frame: height above ground of the wide camera, and the drone-look weight (0..1)."""
    out = []
    for f in tl.frames:
        p = f["wide"]["pos"]
        agl = float(p[2] - world.terrain.sample(p[0], p[1]))
        w = float(smooth(*DRONE_AGL, agl))
        out.append(
            {
                "agl": agl,
                "lens": w if f["chapter"] in LENS_CHAPTERS else 0.0,
                "grade": w if f["chapter"] in GRADE_CHAPTERS else 0.0,
            }
        )
    return out


def drone_lens(tl, weights: list[dict], sensor_mm: float = 24.0) -> list[dict]:
    """Widen the opening and the top of the descent to DRONE_MM, in place in `tl.frames` (so the
    grass LOD, the shutter table and the cameras all see it). Returns the frames it changed."""
    changed = []
    for f, w in zip(tl.frames, weights):
        if w["lens"] <= 0:
            continue
        rec = {"frame": f["frame"], "chapter": f["chapter"], "agl": round(w["agl"], 1)}
        for crop in ("wide", "tall"):
            c = f[crop]
            was = c.get("fov") or math.degrees(2 * math.atan(sensor_mm / 2 / c["lens"]))
            fov = was + w["lens"] * (DRONE_FOV[crop] - was)
            c["fov"] = fov
            c["lens"] = sensor_mm / (2 * math.tan(math.radians(fov) / 2))
            rec[crop] = {"fov": round(fov, 3), "timelineFov": round(was, 3)}
        changed.append(rec)
    return changed


def write_overrides(path: Path, changed: list[dict], tl) -> None:
    """The player projects its overlay with the timeline's cameras: it must use these fovs too."""
    doc = {
        "about": (
            "Camera overrides scene.py applies on top of timeline.json (position and look-at are "
            "unchanged; only the vertical fov, in degrees, for the frames listed). The film player "
            "must use these fovs for its overlay projection."
        ),
        "drone_mm_full_frame": DRONE_MM,
        "fov": {k: round(v, 3) for k, v in DRONE_FOV.items()},
        "chapters": list(LENS_CHAPTERS),
        "fade_agl_m": list(DRONE_AGL),
        "timeline_standin": tl.standin,
        "frames": changed,
    }
    path.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"[scene] {len(changed)} camera overrides -> {path}")


def drone_grade(scene: bpy.types.Scene, tl, weights: list[dict]) -> None:
    """Compositor grade for the drone frames only (the chase keeps its look: weight 0 there).

    A camera's lens, not a render's: slightly more contrast (a power curve pivoted on mid grey,
    in scene-linear before AgX), a touch less saturation (every aerial reference is paler and
    greyer than the render's gold), a soft vignette and a hint of lateral
    chromatic aberration, blended in by the per-frame weight.
    """
    scene.use_nodes = True
    nt = scene.node_tree
    nt.nodes.clear()
    rl = nt.nodes.new("CompositorNodeRLayers")
    comp = nt.nodes.new("CompositorNodeComposite")
    gamma = nt.nodes.new("CompositorNodeGamma")
    k = 1.12
    gamma.inputs["Gamma"].default_value = k
    expo = nt.nodes.new("CompositorNodeExposure")
    expo.inputs["Exposure"].default_value = (k - 1) * -math.log2(
        0.18
    )  # keeps 0.18 at 0.18
    sat = nt.nodes.new("CompositorNodeHueSat")
    sat.inputs["Saturation"].default_value = 0.92
    lens = nt.nodes.new("CompositorNodeLensdist")
    lens.inputs["Dispersion"].default_value = 0.004
    lens.use_fit = True
    mask = nt.nodes.new("CompositorNodeEllipseMask")
    mask.width, mask.height = 1.25, 1.25
    blur = nt.nodes.new("CompositorNodeBlur")
    blur.use_relative = True
    blur.factor_x = blur.factor_y = 30.0
    blur.filter_type = "GAUSS"
    vig = nt.nodes.new("CompositorNodeMapRange")
    vig.inputs["To Min"].default_value = 0.8
    vig.use_clamp = True
    mul = nt.nodes.new("CompositorNodeMixRGB")
    mul.blend_type = "MULTIPLY"
    mix = nt.nodes.new("CompositorNodeMixRGB")
    mix.name = "drone_grade"
    L = nt.links
    L.new(rl.outputs["Image"], gamma.inputs["Image"])
    L.new(gamma.outputs[0], expo.inputs["Image"])
    L.new(expo.outputs[0], sat.inputs["Image"])
    L.new(sat.outputs[0], lens.inputs["Image"])
    L.new(mask.outputs[0], blur.inputs["Image"])
    L.new(blur.outputs[0], vig.inputs["Value"])
    L.new(lens.outputs[0], mul.inputs[1])
    L.new(vig.outputs[0], mul.inputs[2])
    L.new(rl.outputs["Image"], mix.inputs[1])
    L.new(mul.outputs[0], mix.inputs[2])
    L.new(mix.outputs[0], comp.inputs["Image"])
    fac = mix.inputs[0]
    prev = None
    for f, w in zip(tl.frames, weights):
        if prev is not None and abs(w["grade"] - prev) < 1e-4:
            continue
        fac.default_value = w["grade"]
        fac.keyframe_insert("default_value", frame=f["frame"])
        prev = w["grade"]
    for fc in nt.animation_data.action.fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def cameras(scene: bpy.types.Scene, tl, sensor_mm: float = 24.0) -> dict:
    """cam_wide and cam_tall, keyframed every frame from the timeline (position, aim, lens, focus)."""
    cams = {}
    for crop in ("wide", "tall"):
        data = bpy.data.cameras.new(f"cam_{crop}")
        data.sensor_fit = "VERTICAL"
        data.sensor_height = sensor_mm
        data.clip_start = 0.05
        data.clip_end = 20000.0
        data.dof.use_dof = True
        ob = bpy.data.objects.new(f"cam_{crop}", data)
        scene.collection.objects.link(ob)
        ob.rotation_mode = "QUATERNION"
        prev = None
        for f in tl.frames:
            c = f[crop]
            pos = Vector(c["pos"])
            look = Vector(c["look"])
            q = _track(pos, look)
            if prev is not None and prev.dot(q) < 0:
                q.negate()
            prev = q.copy()
            ob.location = pos
            ob.rotation_quaternion = q
            ob.keyframe_insert("location", frame=f["frame"])
            ob.keyframe_insert("rotation_quaternion", frame=f["frame"])
            if "lens" in c:
                data.lens = c["lens"]
            else:
                data.lens = sensor_mm / (2 * math.tan(math.radians(c["fov"]) / 2))
            data.keyframe_insert("lens", frame=f["frame"])
            # Depth of field on the chase only: focus on the robot's body, a shallow f-stop.
            robot = f.get("robot")
            chase = f.get("chapter") == "chase" and robot is not None
            target = Vector(robot) + Vector((0, 0, 0.35)) if robot else look
            data.dof.focus_distance = (target - pos).length
            data.dof.aperture_fstop = CHASE_FSTOP if chase else 22.0
            data.dof.keyframe_insert("focus_distance", frame=f["frame"])
            data.dof.keyframe_insert("aperture_fstop", frame=f["frame"])
        for anim in (ob.animation_data, data.animation_data):
            for fc in anim.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = (
                        "CONSTANT"
                        if fc.data_path.endswith("aperture_fstop")
                        else "LINEAR"
                    )
        cams[crop] = ob
    scene.camera = cams["wide"]
    return cams


def robot(
    scene: bpy.types.Scene, tl, timeline_path: Path, world_path: Path
) -> bpy.types.Object:
    """The robot from tools/film/blender/robot (build_robot) if it exists, else a placeholder box.

    Either way an empty `robot_root` follows the timeline's ground point under the body, so the
    grass can be trampled where the robot stands.
    """
    root = bpy.data.objects.new("robot_root", None)
    scene.collection.objects.link(root)
    for f in tl.frames:
        if f.get("robot"):
            root.location = f["robot"]
            root.keyframe_insert("location", frame=f["frame"])
    try:
        from robot import build_robot  # type: ignore[import-not-found]
    except ImportError:
        build_robot = None
    if build_robot is not None:
        params = inspect.signature(build_robot).parameters
        kw = {}
        # build_robot(scene, timeline_path, world_path, ...) on claude/film-robot as of 020e16a60.
        for name, value in (
            ("scene", scene),
            ("timeline", timeline_path),
            ("timeline_path", timeline_path),
            ("world", world_path),
            ("world_path", world_path),
        ):
            if name in params:
                kw[name] = value
        print("[scene] robot: build_robot", sorted(kw))
        rh = build_robot(**kw)
        carry_pulled(scene, rh)
        return root
    print(
        "[scene] robot: placeholder box (tools/film/blender/robot has no build_robot yet)"
    )
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    box = bpy.context.active_object
    box.name = "robot_placeholder"
    box.scale = (0.9, 0.6, 0.3)
    box.location = (0, 0, 0.45)
    box.parent = root
    mat = bpy.data.materials.new("robot_placeholder")
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (
        0.6,
        0.6,
        0.62,
        1,
    )
    box.data.materials.append(mat)
    return root


# Look-dev close-up of the robot mid-pull (crops hero_wide and hero_tall): locked off 1.9 m out
# at the front-left quarter, 1.2 m up, so the solar top, the dock and both arms read at once.
HERO_FRAME = 238
HERO_OFFSET = (1.25, 0.95, 1.15)  # body frame: +x forward, +y left, +z up (m)
HERO_FOV = {"wide": 34.0, "tall": 56.0}  # vertical, degrees


def hero_cameras(scene: bpy.types.Scene) -> None:
    from mathutils import Vector
    from robot.build import body_at  # type: ignore[import-not-found]

    roots = [o for o in bpy.data.objects if "rangehand_body" in o]
    if not roots:
        return
    body = body_at(roots[0], HERO_FRAME)
    look = body.translation
    pos = body @ Vector(HERO_OFFSET)
    for crop, fov in HERO_FOV.items():
        data = bpy.data.cameras.new(f"cam_hero_{crop}")
        data.sensor_fit = "VERTICAL"
        data.sensor_height = 24.0
        data.lens = 24.0 / (2 * math.tan(math.radians(fov) / 2))
        data.clip_start = 0.05
        data.clip_end = 20000.0
        data.dof.use_dof = True
        data.dof.aperture_fstop = 5.6
        data.dof.focus_distance = (look - pos).length
        ob = bpy.data.objects.new(f"cam_hero_{crop}", data)
        scene.collection.objects.link(ob)
        ob.rotation_mode = "QUATERNION"
        ob.location = pos
        ob.rotation_quaternion = (look - pos).to_track_quat("-Z", "Y")


def carry_pulled(scene: bpy.types.Scene, rh) -> None:
    """Each pulled broom rides in the pulling hand to the robot's hopper (robot.bake_carried)."""
    try:
        from robot import bake_carried  # type: ignore[import-not-found]
    except ImportError:
        return
    if rh is None or "rangehand_pulls" not in rh:
        return
    n = 0
    for ev in json.loads(rh["rangehand_pulls"]):
        plant = bpy.data.objects.get(f"broom_{ev['plant']}")
        if plant is not None and bake_carried(scene, rh, plant, ev["plant"]):
            n += 1
    print(f"[scene] robot carries {n} pulled plants")


def shutter_table(scene: bpy.types.Scene, world, tl) -> None:
    """Per-frame, per-crop shutter from the cameras' image motion (render/settings.py's rule).

    Stored as scene["hex_film_shutter"]; blender_job.py applies the rendered frame's value.
    """
    chapters = [f["chapter"] for f in tl.frames]
    table: dict = {"start": min(f["frame"] for f in tl.frames)}
    for crop in render_settings.FILM_CROPS:
        w, h = render_settings.CROPS[crop]["resolution"]
        cams = [f[crop] for f in tl.frames]
        motion = shutter.image_motion(cams, w / h, world.terrain.sample)
        table[crop] = shutter.shutters(
            motion,
            chapters,
            render_settings.shutter_rule,
            render_settings.SHUTTER["smooth_frames"],
        )
        short = [
            v
            for v in table[crop]
            if v < render_settings.MOTION_BLUR["motion_blur_shutter"]
        ]
        print(
            f"[scene] shutter {crop}: {len(short)} frames shortened, min {min(table[crop]):.3f}"
        )
    scene["hex_film_shutter"] = table


def grass_lod_keys(grass_ob: bpy.types.Object, tl) -> None:
    """Per-frame pixel zoom for the grass density (the wide crop's pixel over a 40-degree one)."""
    mod = grass_ob.modifiers["scatter"]
    ident = grass_ob["socket_ids"]["Zoom"]
    for f in tl.frames:
        fov = f["wide"].get("fov", 40.0)
        zoom = (2 * math.tan(math.radians(fov) / 2) / 1080) / lod.REF_PIXEL
        mod[ident] = zoom
        grass_ob.keyframe_insert(f'modifiers["scatter"]["{ident}"]', frame=f["frame"])


def look(scene: bpy.types.Scene) -> None:
    """Default look stored in the .blend (render/settings.py applies the final settings on Modal)."""
    scene.render.engine = "CYCLES"
    scene.render.fps = 24
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.5


def main() -> None:
    a = args()
    if fetch_assets.fetch(a.assets, check_only=False):
        raise SystemExit("assets missing or bad: see fetch_assets.py output")
    scene = reset_scene()
    world = load_world(a.world)
    tl = load_timeline(a.timeline)
    weights = drone_weights(world, tl)
    changed = drone_lens(tl, weights)
    if a.timeline is None:
        write_overrides(OUT / OVERRIDES, changed, tl)
    frames = [f["frame"] for f in tl.frames]
    scene.frame_start, scene.frame_end = min(frames), max(frames)
    scene.render.fps = tl.fps
    parts = build_world(world, tl, a.assets, haze=not a.no_haze, step=a.lod_step)
    ranch = props.build(
        world,
        parts["terrain"],
        collection("props", bpy.data.collections["world"]),
        parts.get("layout"),
    )
    if not a.no_haze:
        sky.apply_aerial(tl, ranch["materials"])
    props.finish_alpha(ranch["materials"])
    cameras(scene, tl)
    if all("fov" in f["wide"] for f in tl.frames):
        shutter_table(scene, world, tl)
    root = robot(
        scene, tl, a.timeline or OUT / "timeline.json", a.world or OUT / "world.json"
    )
    grass.set_input(parts["grass"], "Robot", root)
    grass.set_input(parts["grass"], "Robot Radius", 0.75)
    grass_lod_keys(parts["grass"], tl)
    # The overwatch drone on the hero robot's dock, with its downwash in the grass.
    build_drone(scene, ground=world.terrain.sample, grass=parts["grass"])
    hero_cameras(scene)
    look(scene)
    drone_grade(scene, tl, weights)
    sky.key_camera_gain([f["frame"] for f in tl.frames], [w["grade"] for w in weights])
    scene["hex_film"] = {"standin_world": world.standin, "standin_timeline": tl.standin}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.no_pack:
        bpy.ops.file.make_paths_relative()
    else:
        bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(a.out), compress=True)
    print(f"[scene] saved {a.out}")


if __name__ == "__main__":
    main()
