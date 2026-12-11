"""Assemble the urban litter still: a city greenway edge, the robot picking up litter, two cameras.

    blender -b --python tools/film/blender/urban/scene_urban.py -- --out ~/.cache/hex-film/blend/urban.blend

One still frame (frame 1) seen by cam_urban_wide (1920x1080) and cam_urban_tall (1080x1920).
Reads the CC0 assets in ~/.cache/hex-film/assets (fetch_assets.py fetches any missing) and packs
every image into the .blend, so the Modal job uploads the one file, like hillside.blend.
The render look is the film's: tools/film/render/settings.py, crops urban_wide and urban_tall.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent / "render"))

import settings as render_settings
from robot import spec
from world import fetch_assets
from world.nodes import collection

from urban import dressing, ground, hero, litter, plants
from urban import layout as L
from urban import materials as M

FRAME = 1
# render/settings.py resets the view exposure to 0 on every render, so brightness lives in the
# light: the HDRI a third of a stop up reads as the clear, dry light of a California late morning.
HDRI_GAIN = 1.25


def args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="scene_urban.py")
    p.add_argument(
        "--out", type=Path, default=Path.home() / ".cache/hex-film/blend/urban.blend"
    )
    p.add_argument("--assets", type=Path, default=fetch_assets.DEFAULT_CACHE)
    p.add_argument(
        "--no-pack", action="store_true", help="keep image paths instead of packing"
    )
    return p.parse_args(argv)


def reset_scene() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "urban"
    scene.unit_settings.system = "METRIC"
    scene.frame_start = scene.frame_end = scene.frame_current = FRAME
    return scene


def sky(scene, assets: Path) -> None:
    """The HDRI, twice: turned so its sun lights the set from SUN_AZIMUTH, and, for camera rays
    only, turned and lowered so the low-tree, open-sky stretch of it stands behind the robot."""
    from world.nodes import Tree, image

    w = bpy.data.worlds.new("urban")
    scene.world = w
    w.use_nodes = True
    t = Tree(w.node_tree)
    t.nodes.clear()
    out = t.n("ShaderNodeOutputWorld")
    gen = t.n("ShaderNodeTexCoord").outputs["Generated"]
    img = image(assets / "hdri/park_parking_8k.hdr")
    light = t.n(
        "ShaderNodeMapping", {"Vector": gen, "Rotation": (0, 0, L.hdri_rotation())}
    )
    env_light = t.n("ShaderNodeTexEnvironment", {"Vector": light.outputs[0]}, image=img)
    # Camera view: bring the view azimuth to +x, pitch the lookup up by BG_DROP (the image moves
    # down), turn back and on to the background stretch of the image.
    a = t.n("ShaderNodeMapping", {"Vector": gen, "Rotation": (0, 0, -L.BG_AZIMUTH)})
    b = t.n(
        "ShaderNodeMapping", {"Vector": a.outputs[0], "Rotation": (0, -L.BG_DROP, 0)}
    )
    c = t.n(
        "ShaderNodeMapping",
        {
            "Vector": b.outputs[0],
            "Rotation": (0, 0, L.hdri_rotation(L.BG_AZIMUTH, L.BG_U) + L.BG_AZIMUTH),
        },
    )
    env_view = t.n("ShaderNodeTexEnvironment", {"Vector": c.outputs[0]}, image=img)
    cam = t.n("ShaderNodeLightPath").outputs["Is Camera Ray"]
    col = t.mix(cam, env_light.outputs[0], env_view.outputs[0])
    bg = t.n("ShaderNodeBackground", {"Color": col, "Strength": HDRI_GAIN})
    t.link(bg.outputs[0], out.inputs["Surface"])
    w.cycles.sampling_method = "MANUAL"
    w.cycles.sample_map_resolution = 4096


def cameras(scene) -> dict:
    """Full-frame bodies (36 mm on the long side), 35-40 mm primes, focused on the robot."""
    focus = bpy.data.objects.new("focus_robot", None)
    focus.location = L.FOCUS
    scene.collection.objects.link(focus)
    cams = {}
    for name, c in L.CAMERAS.items():
        data = bpy.data.cameras.new(name)
        data.sensor_fit = "AUTO"
        data.sensor_width = 36.0
        data.lens = c["lens"]
        data.clip_start, data.clip_end = 0.05, 5000.0
        data.dof.use_dof = True
        data.dof.focus_object = focus
        data.dof.aperture_fstop = c["fstop"]
        data.dof.aperture_blades = 7
        ob = bpy.data.objects.new(name, data)
        pos, look = Vector(c["pos"]), Vector(c["look"])
        ob.location = pos
        ob.rotation_mode = "QUATERNION"
        ob.rotation_quaternion = (look - pos).to_track_quat("-Z", "Y")
        scene.collection.objects.link(ob)
        cams[name] = ob
    scene.camera = cams["cam_urban_wide"]
    return cams


def look(scene) -> None:
    """The film's look stored in the .blend; render/settings.py applies the final settings."""
    render_settings.apply(scene, "urban_wide")
    scene.cycles.device = "CPU"
    scene.render.use_motion_blur = False  # a still: nothing moves


def main() -> None:
    a = args()
    if fetch_assets.fetch(a.assets, check_only=False):
        raise SystemExit("assets missing or bad: see fetch_assets.py output")
    scene = reset_scene()
    root = collection("urban")
    src = collection("urban_sources", linked=False)
    st = L.stance(spec.FEET, spec.FOOT_R, spec.CENTER_HEIGHT, nudge=L.FOOT_NUDGE)
    sky(scene, a.assets)
    set_col = collection("set", root)
    _, gmats = ground.build(set_col, a.assets)
    dressing.build(collection("dressing", root), gmats)
    veg = collection("plants", root)
    grass_mat = M.lawn_grass()
    plants.verge_grass(veg, src, st.feet, grass_mat)
    plants.crack_weeds(veg, src, grass_mat)
    plants.fallen_leaves(veg, src, st.feet)
    plants.street_trees(veg, src, a.assets)
    plants.hedge(veg, src, a.assets)
    trash = litter.build(collection("litter", root))
    h = hero.build_hero(scene, collection("robot", root), st)
    hero.pose_arms(
        h,
        FRAME,
        left_target=L.WRAPPER + (float(L.ground_z(*L.WRAPPER)),),
        right_target=hero.bin_target(h),
        held=trash["held"],
    )
    cameras(scene)
    look(scene)
    scene["hex_film"] = {"scene": "urban", "frame": FRAME}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.no_pack:
        bpy.ops.file.make_paths_relative()
    else:
        bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(a.out), compress=True)
    print(f"[urban] saved {a.out}")


if __name__ == "__main__":
    main()
