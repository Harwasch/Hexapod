"""Assemble the hillside film scene: world + robot + the two keyframed cameras, saved as one .blend.

    blender -b --python tools/film/blender/scene.py -- --out ~/.cache/hex-film/blend/hillside.blend

Reads tools/film/timeline/out/{world,timeline}.json (a stand-in when they do not exist yet) and the
CC0 assets in ~/.cache/hex-film/assets (fetch_assets.py fetches them first if any is missing).
Images are packed into the .blend, so the Modal job can upload the one file.
"""

from __future__ import annotations

import argparse
import inspect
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

CHASE_FSTOP = 4.0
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
        build_robot(**kw)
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


def shutter_table(scene: bpy.types.Scene, world, tl) -> None:
    """Per-frame, per-crop shutter from the cameras' image motion (render/settings.py's rule).

    Stored as scene["hex_film_shutter"]; blender_job.py applies the rendered frame's value.
    """
    chapters = [f["chapter"] for f in tl.frames]
    table: dict = {"start": min(f["frame"] for f in tl.frames)}
    for crop, spec in render_settings.CROPS.items():
        w, h = spec["resolution"]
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
    frames = [f["frame"] for f in tl.frames]
    scene.frame_start, scene.frame_end = min(frames), max(frames)
    scene.render.fps = tl.fps
    parts = build_world(world, tl, a.assets, haze=not a.no_haze, step=a.lod_step)
    ranch = props.build(
        world, parts["terrain"], collection("props", bpy.data.collections["world"])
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
    look(scene)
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
