"""Assemble the base-camp still: the Hub deployed on a gravel pad by the ranch road at golden hour.

    blender -b --python tools/film/blender/basecamp/scene_basecamp.py -- --out ~/.cache/hex-film/blend/basecamp.blend

One still frame (frame 1) seen by cam_basecamp_wide (1920x1080) and cam_basecamp_tall (1080x1920),
rendered with the film's settings through the still crops basecamp_wide and basecamp_tall
(render/settings.py STILL_CROPS). Built from the film's own pieces: world/sky.py's golden sky and
haze, world/grass.py's tufts, world/oaks.py's trees, world/props.py's road, fence and pickup, the
Rangehand (robot/) and the drone (drone/), and the Hub (hub/). The land is a local patch
(layout.py), not the lidar hillside.

A cheap local check (the final goes through render/cli.py like the urban still):

    heavy blender -b ~/.cache/hex-film/blend/basecamp.blend -P tools/film/blender/urban/qa_render.py -- \\
        --crop basecamp_wide --samples 32 --percent 50 --out qa/basecamp_wide.png
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent / "render"))

import settings as render_settings
from hub import layout as HL
from hub import model as HUB
from hub import spec as HS
from urban.plants import _sources, scatter
from world import fetch_assets, grass, oaks, palette, proplayout, props, sky
from world.nodes import collection

from basecamp import layout as L

FRAME = 1


def args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    p = argparse.ArgumentParser(prog="scene_basecamp.py")
    p.add_argument("--out", type=Path, default=Path.home() / ".cache/hex-film/blend/basecamp.blend")
    p.add_argument("--assets", type=Path, default=fetch_assets.DEFAULT_CACHE)
    p.add_argument("--no-pack", action="store_true", help="keep image paths instead of packing")
    p.add_argument("--grass", type=int, default=420000, help="tuft candidates before thinning")
    return p.parse_args(argv)


def reset_scene() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "basecamp"
    scene.unit_settings.system = "METRIC"
    scene.frame_start = scene.frame_end = scene.frame_current = FRAME
    return scene


def timeline_stub() -> SimpleNamespace:
    """The three things world/sky.py reads off a timeline: the sun's direction, elevation, azimuth."""
    d = L.sun_dir()
    return SimpleNamespace(
        sun_dir=d,
        sun_elevation=math.asin(d[2]),
        sun_azimuth=math.atan2(d[0], d[1]) % (2 * math.pi),
    )


# ---------------------------------------------------------------------------------------------
# Land


def _axis(near: float, step_near: float, lo: float, hi: float, step_far: float) -> np.ndarray:
    a = np.arange(lo, -near, step_far)
    b = np.arange(-near, near, step_near)
    c = np.arange(near, hi + 1e-6, step_far)
    return np.concatenate([a, b, c])


def terrain(col) -> bpy.types.Object:
    """A height grid, fine (0.75 m) round the pad and the camera, coarse (10 m) on the hills."""
    xs = _axis(45.0, 0.75, -900.0, 900.0, 10.0)
    ys = np.concatenate([np.arange(-120.0, -45.0, 5.0), np.arange(-45.0, 45.0, 0.75),
                         np.arange(45.0, 1400.0 + 1e-6, 10.0)])
    X, Y = np.meshgrid(xs, ys)
    Z = L.height(X, Y)
    nx, ny = len(xs), len(ys)
    verts = np.stack([X.ravel(), Y.ravel(), Z.ravel()], -1)
    i = np.arange((ny - 1) * (nx - 1))
    r, c = np.divmod(i, nx - 1)
    a = r * nx + c
    faces = np.stack([a, a + 1, a + nx + 1, a + nx], -1)
    me = bpy.data.meshes.new("basecamp_ground")
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.astype(np.float32).ravel())
    me.loops.add(faces.size)
    me.loops.foreach_set("vertex_index", faces.astype(np.int32).ravel())
    me.polygons.add(len(faces))
    me.polygons.foreach_set("loop_start", (np.arange(len(faces)) * 4).astype(np.int32))
    me.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))
    me.update()
    me.validate()
    ob = bpy.data.objects.new("basecamp_ground", me)
    col.objects.link(ob)
    me.materials.append(ground_material())
    print(f"[basecamp] ground {nx} x {ny} = {len(verts)} verts")
    return ob


def ground_material() -> bpy.types.Material:
    """Dry annual grassland seen from afar: gold, straw and bronze drifts, darker in the draws."""
    from world.nodes import new_material

    mat, t = new_material("basecamp_ground")
    out = t.n("ShaderNodeOutputMaterial")
    pos = t.n("ShaderNodeTexCoord").outputs["Object"]
    big = t.n("ShaderNodeTexNoise", {"Vector": pos, "Scale": 0.012, "Detail": 4.0}).outputs[0]
    mid = t.n("ShaderNodeTexNoise", {"Vector": pos, "Scale": 0.09, "Detail": 6.0}).outputs[0]
    fine = t.n("ShaderNodeTexNoise", {"Vector": pos, "Scale": 3.0, "Detail": 8.0}).outputs[0]
    col = t.mix(t.map_range(big, 0.35, 0.65), palette.GOLD, palette.STRAW)
    col = t.mix(t.map_range(mid, 0.45, 0.75), col, palette.BRONZE)
    col = t.mix(t.map_range(fine, 0.3, 0.7), palette.THATCH, col)
    col = t.mix(0.25, col, palette.OCHRE, blend="MULTIPLY")
    bump = t.n("ShaderNodeBump", {"Height": fine, "Strength": 0.6, "Distance": 0.02})
    bsdf = t.n("ShaderNodeBsdfPrincipled", {"Base Color": col, "Roughness": 0.92, "Normal": bump.outputs[0]})
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def ranch(col, ground_ob) -> dict:
    """The road and spur, the gravel pad, the fence beyond the road and a white work pickup:
    world/props.py's own models and materials, draped on this ground."""
    ground = props.Ground(ground_ob)
    mats = {
        "road": props.road_material(),
        "pad": props.pad_material(),
        "paint": props.paint_material(),
        "glass": props.plain("pickup_glass", palette.srgb("#0b0d10"), 0.06, coat=0.0),
        "tyre": props.plain("tyre", palette.srgb("#1b1a19"), 0.85),
        "trim": props.plain("pickup_trim", palette.srgb("#2a2b2c"), 0.5),
        "tail": props.plain("tail_light", palette.srgb("#8a1410"), 0.25),
        "lamp": props.plain("head_lamp", palette.srgb("#d8dcdc"), 0.1),
        "galv": props.galvanised_material(),
        "post": props.wood_post_material(),
        "wire": props.plain("fence_wire", palette.srgb("#5d5b55"), 0.6, metal=0.6),
        "tpost": props.plain("fence_tpost", palette.srgb("#3f4a3a"), 0.55, metal=0.4),
    }
    road = proplayout.resample(L.ROAD, 1.0)
    for name, line in (("ranch_road", road), ("pad_spur", proplayout.resample(L.ROAD_SPUR, 0.5))):
        ob = bpy.data.objects.new(name, props.draped_strip(name, line, proplayout.ROAD_HALF, props.ROAD_COLUMNS,
                                                            ground, 0.03))
        ob.data.materials.append(mats["road"])
        col.objects.link(ob)
    pad = bpy.data.objects.new("hub_pad", props.pad_mesh("hub_pad", L.HUB_POS, L.PAD_RADIUS, ground, 0.02))
    pad.data.materials.append(mats["pad"])
    col.objects.link(pad)
    fence_line = proplayout.resample(L.FENCE, 1.0)
    lay = proplayout.Layout(
        road=road,
        fences=[fence_line],
        posts=proplayout.posts_along(fence_line, proplayout.FENCE_SPACING, np.random.default_rng(5)),
        corner_posts=np.zeros((0, 2)),
    )
    props.fence(col, mats, ground, lay)
    props.pickup(col, mats, ground, L.PICKUP["pos"], L.PICKUP["yaw"])
    return {"materials": list(mats.values()), "road": road}


def grass_tufts(col, src_parent, road: np.ndarray, n: int) -> bpy.types.Object:
    """world/grass.py's tufts, scattered over the ground the cameras see within ~70 m, thinned
    with distance, kept off the pad, the road and the spur."""
    mat = grass.material(None, None)
    meshes, weights = [], []
    for k, (name, weight, leaves, leaf_len, culms, culm_h, kind) in enumerate(grass.TUFT_KINDS):
        me = grass.make_tuft(f"bc_{name}", 1000 + k, leaves, leaf_len, culms, culm_h, kind)
        me.materials.append(mat)
        meshes.append(me)
        weights.append(weight)
    src = _sources("basecamp_tufts", src_parent, meshes)
    rng = np.random.default_rng(11)
    cam = np.array(L.CAMERAS["cam_basecamp_wide"]["pos"][:2])
    # Polar samples round the eye-level (tall) camera, looking north: dense near, sparse to 110 m.
    cam = np.array(L.CAMERAS["cam_basecamp_tall"]["pos"][:2])
    rr = 110.0 * np.sqrt(rng.random(n)) ** 1.6
    th = math.radians(95.0) + rng.uniform(-1.0, 1.0, n) * math.radians(70.0)
    x = cam[0] + rr * np.cos(th)
    y = cam[1] + rr * np.sin(th)
    keep = rng.random(n) < np.clip(1.4 - rr / 70.0, 0.12, 1.0)
    # Feathered edges: the grass thins over a metre or two into the pad and the road, trampled
    # and broken up by noise, instead of stopping on a line.
    jitter = 0.6 * L._noise(x / 3.0, y / 3.0)
    rp = np.hypot((x - L.HUB_POS[0]) / 1.25, y - L.HUB_POS[1]) / L.PAD_RADIUS + 0.25 * jitter
    p_pad = np.clip((rp - 0.75) / 0.35, 0.0, 1.0)
    from mathutils.kdtree import KDTree

    line = np.concatenate([road, proplayout.resample(L.ROAD_SPUR, 0.5)])
    kd = KDTree(len(line))
    for i, (lx, ly) in enumerate(line):
        kd.insert((lx, ly, 0.0), i)
    kd.balance()
    d = np.array([kd.find((px, py, 0.0))[2] for px, py in zip(x, y, strict=True)])
    p_road = np.clip((d - proplayout.ROAD_HALF * 0.8 + 0.8 * jitter) / 1.6, 0.0, 1.0)
    keep &= rng.random(n) < p_pad * p_road
    # Short, sparse tufts where they thin (trampled), full height out in the field.
    edge = np.minimum(p_pad, p_road)
    x, y, edge = x[keep], y[keep], edge[keep]
    z = L.height(x, y) - 0.01
    m = len(x)
    p = np.array(weights, float) / sum(weights)
    kinds = rng.choice(len(meshes), m, p=p)
    rots = np.stack([rng.normal(0, 0.06, m), rng.normal(0, 0.06, m), rng.uniform(0, 2 * math.pi, m)], -1)
    s = rng.uniform(0.75, 1.25, m) * (0.45 + 0.55 * edge)
    print(f"[basecamp] grass: {m} tufts")
    return scatter("basecamp_grass", col, src, np.stack([x, y, z], -1), kinds, rots, np.stack([s, s, s], -1))


def trees(col, src_parent, assets: Path) -> int:
    mats = {
        "bark": oaks.bark_material(assets),
        "valley": oaks.leaf_material("oak_leaf_valley", palette.VALLEY_LEAF),
        "blue": oaks.leaf_material("oak_leaf_blue", palette.BLUE_LEAF),
    }
    mats["wide"] = mats["valley"]
    variants = {}
    for sp, seeds in {"valley": (101, 102), "blue": (201, 202), "wide": (301,)}.items():
        for seed in seeds:
            for tier, detail in (("near", 1.0), ("far", 0.45)):
                name = f"bc_oak_{sp}_{tier}_{seed}"
                vc = collection(name, src_parent)
                ob = bpy.data.objects.new(name, oaks.make_variant(name, sp, seed, detail, mats))
                vc.objects.link(ob)
                variants.setdefault((sp, tier), []).append(vc)
    cam = np.array(L.CAMERAS["cam_basecamp_wide"]["pos"][:2])
    placed = L.oaks()
    for i, o in enumerate(placed):
        x, y = o["pos"]
        tier = "near" if np.hypot(x - cam[0], y - cam[1]) < 200 else "far"
        choices = variants[(o["species"], tier)]
        e = bpy.data.objects.new(f"bc_oak_{i:03d}", None)
        e.instance_type = "COLLECTION"
        e.instance_collection = choices[i % len(choices)]
        e.location = (x, y, float(L.height(x, y)) - 0.1)
        e.rotation_euler = (0, 0, o["yaw"])
        e.scale = (o["scale"],) * 3
        col.objects.link(e)
    return len(placed)


# ---------------------------------------------------------------------------------------------
# The base


def base(scene, col) -> bpy.types.Object:
    hub_col = collection("hub", col)
    root = HUB.build_hub(scene, (*L.HUB_POS, 0.0), L.HUB_HEADING, deployed=1.0, docked=3, coll=hub_col)
    v = HS.VARIANTS[HS.HERO]
    # One robot on the outdoor charge mat (parked, charging), one walking out to work.
    ox, oy = HS.out_pad_centre(v)
    HL.place_robot(hub_col, root, "rangehand_charging", (ox, oy), math.radians(100), "parked", z=0.035)
    w = L.WALKER_WORLD
    HL.place_robot(hub_col, root, "rangehand_walking", L.world_to_hub(w["xy"]), w["yaw_world"] - L.HUB_HEADING,
                   "walking", phase=0.3)
    return root


def cameras(scene) -> dict:
    focus = bpy.data.objects.new("focus_hub", None)
    focus.location = L.FOCUS
    scene.collection.objects.link(focus)
    cams = {}
    for name, c in L.CAMERAS.items():
        data = bpy.data.cameras.new(name)
        data.sensor_fit = "AUTO"
        data.sensor_width = 36.0
        data.lens = c["lens"]
        data.clip_start, data.clip_end = 0.05, 6000.0
        data.dof.use_dof = True
        data.dof.focus_object = focus
        data.dof.aperture_fstop = c["fstop"]
        ob = bpy.data.objects.new(name, data)
        pos, look = Vector(c["pos"]), Vector(c["look"])
        pos.z += float(L.height(pos.x, pos.y))
        ob.location = pos
        ob.rotation_mode = "QUATERNION"
        ob.rotation_quaternion = (look - pos).to_track_quat("-Z", "Y")
        scene.collection.objects.link(ob)
        cams[name] = ob
    scene.camera = cams["cam_basecamp_wide"]
    return cams


def look(scene) -> None:
    render_settings.apply(scene, "basecamp_wide")
    scene.cycles.device = "CPU"
    scene.render.use_motion_blur = False


def main() -> None:
    a = args()
    if fetch_assets.fetch(a.assets, check_only=False):
        raise SystemExit("assets missing or bad: see fetch_assets.py output")
    scene = reset_scene()
    root = collection("basecamp")
    src = collection("basecamp_sources", linked=False)
    tl = timeline_stub()
    sky.build(tl, collection("sky", root))
    land = collection("land", root)
    g = terrain(land)
    r = ranch(collection("ranch", root), g)
    grass_tufts(collection("grass", root), src, r["road"], a.grass)
    print(f"[basecamp] oaks: {trees(collection('oaks', root), src, a.assets)}")
    base(scene, root)
    cameras(scene)
    print(f"[basecamp] aerial perspective in {sky.apply_aerial(tl, bpy.data.materials)} materials")
    props.finish_alpha(r["materials"])
    look(scene)
    scene["hex_film"] = {"scene": "basecamp", "frame": FRAME}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.no_pack:
        bpy.ops.file.make_paths_relative()
    else:
        bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(a.out), compress=True)
    print(f"[basecamp] saved {a.out}")


if __name__ == "__main__":
    main()
