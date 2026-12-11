"""Scale cues on the open hillside: coyote brush shrubs in the draws and grey rocks on the knolls.

A dry grassland seen from 100 m with nothing on it reads as sand dunes; a scatter of dark shrubs and
pale rocks tells the eye how big the hill is. Placed once in Python (static, no per-frame cost),
kept off the swath, instanced by geometry nodes from a handful of meshes.
"""

from __future__ import annotations

import math

import bpy
import numpy as np

from . import oaks, palette
from .nodes import collection, geo_group, group_input, new_material
from .standin import fbm, smooth

SHRUB = oaks.Species(
    1.5,
    1.1,
    0.035,
    0.08,
    0.25,
    (3, 5),
    0.55,
    0.75,
    0.0,
    0.3,
    0.9,
    0.1,
    0.035,
    1.6,
    palette.srgb("#3d4a26"),
    (30, 44),
)


def rock_mesh(name: str, seed: int) -> bpy.types.Mesh:
    rng = np.random.default_rng(seed)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0)
    ob = bpy.context.active_object
    me = ob.data
    v = np.zeros(len(me.vertices) * 3)
    me.vertices.foreach_get("co", v)
    v = v.reshape(-1, 3)
    n = v / np.linalg.norm(v, axis=1, keepdims=True)
    off = rng.uniform(0, 100, 3)
    bump = fbm(n[:, 0] * 1.7 + off[0], n[:, 1] * 1.7 + n[:, 2] * 0.9 + off[1], 4)
    # Weathered sandstone: blocky, flat-topped, buried for a third of its height.
    r = 1 + 0.35 * bump
    v = (
        n
        * r[:, None]
        * np.array(
            [rng.uniform(0.9, 1.4), rng.uniform(0.7, 1.0), rng.uniform(0.45, 0.65)]
        )
    )
    v[:, 2] = np.minimum(v[:, 2], 0.42) - 0.18
    me.vertices.foreach_set("co", v.ravel())
    me.update()
    me.name = name
    for p in me.polygons:
        p.use_smooth = True
    bpy.data.objects.remove(ob)
    return me


def rock_material() -> bpy.types.Material:
    mat, t = new_material("rock")
    out = t.n("ShaderNodeOutputMaterial")
    pos = t.n("ShaderNodeNewGeometry").outputs["Position"]
    n1 = t.n(
        "ShaderNodeTexNoise", {"Vector": pos, "Scale": 6.0, "Detail": 6.0}
    ).outputs[0]
    lichen = t.n("ShaderNodeTexVoronoi", {"Vector": pos, "Scale": 9.0}).outputs[
        "Distance"
    ]
    col = t.mix(
        t.map_range(n1, 0.35, 0.65), palette.srgb("#8d877b"), palette.srgb("#b3ab98")
    )
    col = t.mix(
        t.math("MULTIPLY", t.map_range(lichen, 0.25, 0.1), 0.6),
        col,
        palette.srgb("#c7b98a"),
    )
    bump = t.n("ShaderNodeBump", {"Height": n1, "Strength": 0.4, "Distance": 0.05})
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {"Base Color": col, "Roughness": 0.85, "Normal": bump.outputs[0]},
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def instancer_group() -> bpy.types.NodeTree:
    ng, t = geo_group("scatter_instances")
    group_input(ng, "Sources", "NodeSocketCollection")
    gi = t.n("NodeGroupInput")
    go = t.n("NodeGroupOutput")
    coll = t.n(
        "GeometryNodeCollectionInfo",
        {
            "Collection": gi.outputs["Sources"],
            "Separate Children": True,
            "Reset Children": True,
        },
        transform_space="ORIGINAL",
    )

    def attr(name, kind="FLOAT"):
        return t.n(
            "GeometryNodeInputNamedAttribute", {"Name": name}, data_type=kind
        ).outputs["Attribute"]

    rot = t.n("ShaderNodeCombineXYZ", {"Z": attr("yaw")}).outputs[0]
    pick = attr("pick", "INT")
    s = attr("scale")
    inst = t.n(
        "GeometryNodeInstanceOnPoints",
        {
            "Points": gi.outputs[0],
            "Instance": coll.outputs[0],
            "Pick Instance": True,
            "Instance Index": pick,
            "Rotation": rot,
            "Scale": t.n("ShaderNodeCombineXYZ", {"X": s, "Y": s, "Z": s}).outputs[0],
        },
    )
    t.link(inst.outputs[0], go.inputs[0])
    return ng


def build(
    world,
    terrain_height,
    col: bpy.types.Collection,
    src_parent: bpy.types.Collection,
    radius: float = 650.0,
) -> bpy.types.Object:
    rng = np.random.default_rng(77)
    mats = {
        "bark": oaks.bark_material_cached(),
        "shrub": oaks.leaf_material("shrub_leaf", SHRUB.leaf_color),
    }
    src = collection("scatter_sources", src_parent)
    n_shrub = 3
    for k in range(n_shrub):
        tree = oaks.Tree(SHRUB, 4000 + k, 0.8).build()
        me = oaks.variant_mesh(
            f"shrub_{k}", tree, SHRUB, 4000 + k, 0.8, mats["bark"], mats["shrub"]
        )
        ob = bpy.data.objects.new(f"src_{k:02d}_shrub", me)
        src.objects.link(ob)
    rmat = rock_material()
    for k in range(3):
        me = rock_mesh(f"rock_{k}", 4100 + k)
        me.materials.append(rmat)
        ob = bpy.data.objects.new(f"src_{k + n_shrub:02d}_rock", me)
        src.objects.link(ob)

    # Candidates over a disc round the work; shrubs in the draws, rocks on the dry knolls.
    n = 60000
    xy = rng.uniform(-radius, radius, (n, 2))
    xy = xy[np.hypot(xy[:, 0], xy[:, 1]) < radius]
    x, y = xy[:, 0], xy[:, 1]
    sw = world.swath or {"x0": 0, "x1": 0, "y0": 0, "y1": 0}
    ox = np.maximum(np.maximum(sw["x0"] - x, x - sw["x1"]), 0)
    oy = np.maximum(np.maximum(sw["y0"] - y, y - sw["y1"]), 0)
    off_swath = np.hypot(ox, oy) > 4.0
    h = terrain_height(x, y)
    e = 3.0
    lap = (
        terrain_height(x + e, y)
        + terrain_height(x - e, y)
        + terrain_height(x, y + e)
        + terrain_height(x, y - e)
    ) / 4 - h
    patch = fbm(x * 0.012 + 3, y * 0.012 - 7)
    p_shrub = (0.04 + 0.5 * smooth(0.0, 0.3, lap)) * smooth(-0.15, 0.25, patch)
    p_rock = (
        0.3
        * smooth(0.0, -0.25, lap)
        * smooth(0.05, 0.35, fbm(x * 0.02 - 9, y * 0.02 + 4))
    )
    roll = rng.random(len(x))
    shrub = off_swath & (roll < p_shrub)
    rock = off_swath & ~shrub & (roll < p_shrub + p_rock)
    if world.shrubs is not None:
        # The real place: shrubs only where its imagery shows brush (world.json "shrubs"), and
        # no made-up rocks (its grassland shows none; from the air they read as white specks).
        shrub[:] = False
        rock[:] = False
    keep = shrub | rock
    pts = np.stack([x[keep], y[keep], h[keep] - 0.05], axis=1)
    pick = np.where(
        shrub[keep],
        rng.integers(0, n_shrub, keep.sum()),
        rng.integers(n_shrub, n_shrub + 3, keep.sum()),
    )
    scale = np.where(
        shrub[keep],
        rng.uniform(0.6, 1.5, keep.sum()),
        rng.uniform(0.25, 1.1, keep.sum()) ** 1.5,
    )
    yaw = rng.uniform(0, 2 * math.pi, keep.sum())
    n_real = 0
    if world.shrubs:
        real = np.array([s["pos"] for s in world.shrubs], dtype=np.float64)
        n_real = len(real)
        pts = np.concatenate([pts, real])
        pick = np.concatenate([pick, np.arange(n_real) % n_shrub])
        scale = np.concatenate([scale, [s["scale"] for s in world.shrubs]])
        yaw = np.concatenate([yaw, [s["yaw"] for s in world.shrubs]])

    me = bpy.data.meshes.new("scatter_points")
    me.vertices.add(len(pts))
    me.vertices.foreach_set("co", pts.astype(np.float32).ravel())
    for name, kind, vals in (
        ("pick", "INT", pick.astype(np.int32)),
        ("scale", "FLOAT", scale.astype(np.float32)),
        ("yaw", "FLOAT", yaw.astype(np.float32)),
    ):
        a = me.attributes.new(name, kind, "POINT")
        a.data.foreach_set("value", vals)
    ob = bpy.data.objects.new("scatter", me)
    col.objects.link(ob)
    mod = ob.modifiers.new("instances", "NODES")
    ng = instancer_group()
    mod.node_group = ng
    ident = next(
        i.identifier
        for i in ng.interface.items_tree
        if i.item_type == "SOCKET" and i.name == "Sources"
    )
    mod[ident] = src
    print(
        f"[scatter] {int(shrub.sum()) + n_real} shrubs ({n_real} from the imagery), "
        f"{int(rock.sum())} rocks"
    )
    return ob
