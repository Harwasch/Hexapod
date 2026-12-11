"""Living things on the set: verge grass, weeds in the cracks, fallen leaves and street trees.

Every scatter is placed in Python (numpy, seeded) and instanced by one small geometry-nodes
group, so the layout is deterministic and keeps the robot's feet and the litter clear.
"""

from __future__ import annotations

import dataclasses
import math

import bpy
import numpy as np
from world import grass as G
from world import oaks
from world.nodes import collection
from world.palette import srgb

from . import layout as L
from . import materials as M

# name, leaves, leaf length, culms, culm height, kind (world/grass.py's tuft builder)
VERGE_TUFTS = [
    ("lawn_a", (16, 26), (0.05, 0.13), (0, 1), (0.14, 0.24), "brome"),
    ("lawn_b", (12, 20), (0.06, 0.15), (0, 0), (0.1, 0.2), "brome"),
    ("lawn_c", (18, 30), (0.04, 0.1), (0, 1), (0.12, 0.2), "barley"),
    ("ragged", (8, 12), (0.08, 0.2), (2, 4), (0.22, 0.38), "oat"),
]
CRACK_TUFTS = [
    ("crack_a", (5, 9), (0.03, 0.08), (0, 1), (0.08, 0.14), "brome"),
    ("crack_b", (4, 7), (0.04, 0.1), (1, 2), (0.1, 0.18), "barley"),
]


def scatter_group() -> bpy.types.NodeTree:
    """Points (a vertex-only mesh with kind, rot and scale attributes) to collection instances."""
    ng = bpy.data.node_groups.get("urban_scatter")
    if ng:
        return ng
    ng = bpy.data.node_groups.new("urban_scatter", "GeometryNodeTree")
    ng.interface.new_socket(
        "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
    )
    ng.interface.new_socket(
        "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
    )
    ng.interface.new_socket(
        "Source", in_out="INPUT", socket_type="NodeSocketCollection"
    )
    n, lk = ng.nodes, ng.links
    gi, go = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    pts = n.new("GeometryNodeMeshToPoints")
    ci = n.new("GeometryNodeCollectionInfo")
    ci.transform_space = "ORIGINAL"
    ci.inputs["Separate Children"].default_value = True
    ci.inputs["Reset Children"].default_value = True
    inst = n.new("GeometryNodeInstanceOnPoints")
    inst.inputs["Pick Instance"].default_value = True
    kind = n.new("GeometryNodeInputNamedAttribute")
    kind.data_type = "INT"
    kind.inputs["Name"].default_value = "kind"
    rot = n.new("GeometryNodeInputNamedAttribute")
    rot.data_type = "FLOAT_VECTOR"
    rot.inputs["Name"].default_value = "rot"
    scl = n.new("GeometryNodeInputNamedAttribute")
    scl.data_type = "FLOAT_VECTOR"
    scl.inputs["Name"].default_value = "scale"
    lk.new(gi.outputs["Geometry"], pts.inputs["Mesh"])
    lk.new(gi.outputs["Source"], ci.inputs["Collection"])
    lk.new(pts.outputs[0], inst.inputs["Points"])
    lk.new(ci.outputs[0], inst.inputs["Instance"])
    lk.new(kind.outputs["Attribute"], inst.inputs["Instance Index"])
    lk.new(rot.outputs["Attribute"], inst.inputs["Rotation"])
    lk.new(scl.outputs["Attribute"], inst.inputs["Scale"])
    lk.new(inst.outputs[0], go.inputs["Geometry"])
    return ng


def scatter(name: str, col, source, pts, kinds, rots, scales) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(pts))
    me.vertices.foreach_set("co", np.asarray(pts, np.float32).ravel())
    for attr, typ, data in (
        ("kind", "INT", kinds),
        ("rot", "FLOAT_VECTOR", rots),
        ("scale", "FLOAT_VECTOR", scales),
    ):
        a = me.attributes.new(attr, typ, "POINT")
        a.data.foreach_set(
            "value" if typ == "INT" else "vector",
            np.asarray(data, np.int32 if typ == "INT" else np.float32).ravel(),
        )
    ob = bpy.data.objects.new(name, me)
    col.objects.link(ob)
    mod = ob.modifiers.new("scatter", "NODES")
    mod.node_group = scatter_group()
    mod[mod.node_group.interface.items_tree["Source"].identifier] = source
    return ob


def _sources(name, parent, meshes) -> bpy.types.Collection:
    src = collection(name, parent, linked=False)
    for i, me in enumerate(meshes):
        ob = bpy.data.objects.new(f"{name}_{i:02d}", me)
        src.objects.link(ob)
    return src


def _clear(x, y, spots, r):
    keep = np.ones(len(x), bool)
    for sx, sy in spots:
        keep &= np.hypot(x - sx, y - sy) > r
    return keep


def verge_grass(col, src_parent, feet, mat) -> bpy.types.Object:
    meshes = []
    for k, (name, *args) in enumerate(VERGE_TUFTS):
        me = G.make_tuft(name, 4000 + k, *args)
        me.materials.append(mat)
        meshes.append(me)
    src = _sources("urban_tufts", src_parent, meshes)
    rng = np.random.default_rng(21)
    n = 70000
    x = rng.uniform(-16, 16, n)
    y = rng.uniform(L.VERGE[0] + 0.03, L.VERGE[1] - 0.03, n)
    # Patchy: thick where it is watered, thin and bare in drifts, sparse at the slab edge.
    dens = 0.5 + 0.5 * np.tanh(1.6 * L._fbm(x, y, seed=31, base=1.3))
    dens *= np.clip((y - L.VERGE[0]) / 0.12, 0.3, 1.0)
    far = np.abs(x) > 9
    keep = rng.random(n) < np.where(far, 0.5 * dens, dens)
    keep &= np.hypot(x - L.TREE[0], y - L.TREE[1]) > 0.42
    keep &= ~(
        (np.abs(x - L.BENCH["x"]) < L.BENCH["pad"][0] / 2 + 0.05)
        & (np.abs(y - L.BENCH["y"]) < L.BENCH["pad"][1] / 2 + 0.05)
    )
    keep &= _clear(x, y, [(f[0], f[1]) for f in feet], 0.07)
    keep &= _clear(x, y, [L.WRAPPER], 0.15) & _clear(x, y, [L.BOTTLE], 0.16)
    x, y = x[keep], y[keep]
    z = L.ground_z(x, y) - 0.004
    m = len(x)
    kinds = rng.choice(len(meshes), m, p=[0.35, 0.3, 0.25, 0.1])
    rots = np.stack(
        [
            rng.normal(0, 0.08, m),
            rng.normal(0, 0.08, m),
            rng.uniform(0, 2 * math.pi, m),
        ],
        -1,
    )
    s = rng.uniform(0.7, 1.25, m) * (0.75 + 0.35 * dens[keep])
    print(f"[urban] verge grass: {m} tufts")
    return scatter(
        "verge_grass",
        col,
        src,
        np.stack([x, y, z], -1),
        kinds,
        rots,
        np.stack([s, s, s], -1),
    )


def crack_weeds(col, src_parent, mat) -> bpy.types.Object:
    """Weeds where water collects: sidewalk joints, the slab-verge edge and the kerb-gutter line."""
    meshes = []
    for k, (name, *args) in enumerate(CRACK_TUFTS):
        me = G.make_tuft(name, 4100 + k, *args)
        me.materials.append(mat)
        meshes.append(me)
    meshes.append(rosette("rosette"))
    meshes[-1].materials.append(M.plain("urban_rosette", srgb("#56692f"), rough=0.55))
    src = _sources("urban_crack_weeds", src_parent, meshes)
    rng = np.random.default_rng(41)
    pts = []
    for i in range(int(L.X_RANGE[0] / L.SLAB) + 1, int(L.X_RANGE[1] / L.SLAB)):
        x = i * L.SLAB
        for _ in range(int(rng.integers(0, 4))):
            y = rng.uniform(*L.SIDEWALK)
            pts.append(
                (x + rng.normal(0, 0.004), y, float(L.slab_top(x - 0.01)) - 0.006)
            )
    for _ in range(160):
        x = rng.uniform(-14, 14)
        pts.append((x, L.GUTTER[0] + rng.uniform(0.0, 0.03), L.ROAD_Z + 0.004))
    pts = np.array(pts)
    m = len(pts)
    kinds = rng.choice(3, m, p=[0.45, 0.25, 0.3])
    rots = np.stack([np.zeros(m), np.zeros(m), rng.uniform(0, 2 * math.pi, m)], -1)
    s = rng.uniform(0.6, 1.2, m)
    return scatter("crack_weeds", col, src, pts, kinds, rots, np.stack([s, s, s], -1))


def rosette(name: str) -> bpy.types.Mesh:
    """A flat weed rosette (dandelion-like): 9 to 12 lobed leaves round a centre, lying low."""
    rng = np.random.default_rng(7)
    verts, faces = [], []
    for k in range(11):
        a = 2 * math.pi * k / 11 + rng.normal(0, 0.15)
        ln = rng.uniform(0.06, 0.11)
        c, s = math.cos(a), math.sin(a)
        base = len(verts)
        for j in range(6):
            t = j / 5
            w = (
                0.012
                * math.sin(math.pi * min(t * 1.15, 1.0))
                * (1 + 0.35 * math.sin(t * 14))
            )
            r = ln * t
            z = 0.012 * math.sin(math.pi * t * 0.8)
            verts += [
                (r * c - w * s, r * s + w * c, z),
                (r * c + w * s, r * s - w * c, z),
            ]
        for j in range(5):
            i0 = base + 2 * j
            faces.append((i0, i0 + 1, i0 + 3, i0 + 2))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    return me


def leaf_mesh(name: str, seed: int) -> bpy.types.Mesh:
    """A dry plane-tree leaf: five-lobed outline on three rings, so it can cup, curl along its
    length, roll its margins up and twist, the way leaves dry on pavement."""
    rng = np.random.default_rng(seed)
    n = 40
    outline = []
    for k in range(n):
        a = 2 * math.pi * k / n
        lobes = 0.62 + 0.38 * abs(math.cos(2.5 * a)) ** 0.6
        outline.append(0.075 * lobes * (0.55 if math.sin(a) < -0.6 else 1.0))
    curl = rng.uniform(4.0, 12.0)
    cup = rng.uniform(2.0, 5.0)
    roll = rng.uniform(0.004, 0.014)
    twist = rng.normal(0, 3.0)
    verts = [(0.0, 0.0, 0.0)]
    rings = (0.35, 0.7, 1.0)
    for s in rings:
        for k in range(n):
            a = 2 * math.pi * k / n
            r = outline[k] * s
            x, y = r * math.cos(a), r * math.sin(a)
            z = (
                cup * (x * x + y * y)
                + curl * max(0.0, y) ** 2
                + roll * s**3
                + twist * x * y
            )
            verts.append((x, y, z))
    faces = [(0, 1 + k, 1 + (k + 1) % n) for k in range(n)]
    for ri in range(len(rings) - 1):
        o0, o1 = 1 + ri * n, 1 + (ri + 1) * n
        faces += [
            (o0 + k, o1 + k, o1 + (k + 1) % n, o0 + (k + 1) % n) for k in range(n)
        ]
    stem = len(verts)
    verts += [(0.0, -0.002, 0.0), (0.0, 0.002, 0.0), (0.004, -0.045, 0.01)]
    faces.append((stem, stem + 1, stem + 2))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    for p in me.polygons:
        p.use_smooth = True
    return me


def fallen_leaves(col, src_parent, feet) -> bpy.types.Object:
    mat = M.leaf_litter()
    meshes = []
    for k in range(6):
        me = leaf_mesh(f"leaf_{k}", 70 + k)
        me.materials.append(mat)
        meshes.append(me)
    src = _sources("urban_leaves", src_parent, meshes)
    rng = np.random.default_rng(51)
    # More under the tree's crown and drifted against the kerb; a scatter everywhere else.
    groups = [
        (rng.uniform(-12, 12, 700), rng.uniform(L.VERGE[0], L.VERGE[1], 700)),
        (
            L.TREE[0] + rng.normal(0, 1.6, 160),
            rng.uniform(L.SIDEWALK[0], L.VERGE[1], 160),
        ),
        (rng.uniform(-14, 14, 420), L.GUTTER[0] + np.abs(rng.normal(0, 0.12, 420))),
        (rng.uniform(-8, 8, 30), rng.uniform(*L.SIDEWALK, 30)),
    ]
    x = np.concatenate([g[0] for g in groups])
    y = np.concatenate([g[1] for g in groups])
    keep = _clear(x, y, [(f[0], f[1]) for f in feet], 0.06) & _clear(
        x, y, [L.WRAPPER], 0.08
    )
    x, y = x[keep], y[keep]
    z = L.ground_z(x, y) + 0.002
    z = np.where((y >= L.GUTTER[0]) & (y < L.GUTTER[1]), L.ROAD_Z + 0.01, z)
    m = len(x)
    flip = rng.random(m) < 0.3
    rots = np.stack(
        [
            np.where(flip, math.pi, 0) + rng.normal(0, 0.25, m),
            rng.normal(0, 0.25, m),
            rng.uniform(0, 2 * math.pi, m),
        ],
        -1,
    )
    z = z + np.where(flip, 0.02, 0.0)
    s = rng.uniform(0.45, 0.8, m)
    print(f"[urban] fallen leaves: {m}")
    return scatter(
        "fallen_leaves",
        col,
        src,
        np.stack([x, y, z], -1),
        rng.integers(0, 6, m),
        rots,
        np.stack([s, s, s], -1),
    )


# A London plane: the street tree of California cities. Taller crown base (street clearance),
# rounder and less droopy than the oaks; same space-colonisation grower (world/oaks.py).
PLANE = oaks.Species(
    9.0,
    3.8,
    0.17,
    2.4,
    3.0,
    (6, 8),
    0.42,
    0.85,
    0.03,
    0.2,
    0.32,
    0.05,
    0.13,
    1.1,
    srgb("#53662f"),
    (40, 58),
)


OPEN_PLANE = dataclasses.replace(PLANE, cluster_leaves=(12, 20), masses=(5, 6))


def street_trees(col, src_parent, assets):
    mats = {
        "bark": oaks.bark_material(assets),
        "leaf": oaks.leaf_material("urban_plane_leaf", PLANE.leaf_color),
    }
    variants = []
    # The near tree (seed 504) is only seen as its shadow: an open crown, so the shadow it casts
    # is a dapple of sun flecks rather than a solid shade.
    for seed, sp in ((504, OPEN_PLANE), (501, PLANE), (502, PLANE), (503, PLANE)):
        tree = oaks.Tree(sp, seed, 1.0).build()
        me = oaks.variant_mesh(
            f"plane_{seed}", tree, sp, seed, 1.0, mats["bark"], mats["leaf"]
        )
        vc = collection(f"plane_{seed}", src_parent, linked=False)
        vc.objects.link(bpy.data.objects.new(f"plane_{seed}", me))
        variants.append(vc)
    near, variants = variants[0], variants[1:]
    placed = []
    spots = [(L.TREE, 1.0, 0.4)] + [
        (p, 1.25 + 0.1 * (i % 3), 1.3 * i) for i, p in enumerate(L.FAR_TREES)
    ]
    spots += [
        ((x, 1.5), 1.05, 0.9 * k) for k, x in enumerate((-9.6, -16.5, 10.6, 18.0))
    ]
    for i, ((x, y), s, yaw) in enumerate(spots):
        e = bpy.data.objects.new(f"street_tree_{i}", None)
        e.instance_type = "COLLECTION"
        e.instance_collection = near if i == 0 else variants[i % len(variants)]
        e.location = (x, y, float(L.ground_z(x, y)) - 0.03)
        e.rotation_euler = (0, 0, yaw)
        e.scale = (s, s, s)
        col.objects.link(e)
        placed.append(e)
    return placed


# A clipped privet-like shrub for the hedge across the street: dense, dark, flat-topped.
SHRUB = oaks.Species(
    1.9,
    0.95,
    0.035,
    0.2,
    0.3,
    (4, 6),
    0.55,
    0.9,
    0.05,
    0.15,
    0.5,
    0.05,
    0.05,
    1.4,
    srgb("#3d4f26"),
    (36, 52),
)


def hedge(col, src_parent, assets):
    """Shrubs every 1.1 m behind the far railing, with a gap a parked car shows through."""
    leaf = oaks.leaf_material("urban_shrub_leaf", SHRUB.leaf_color)
    variants = []
    for seed in (611, 612, 613):
        tree = oaks.Tree(SHRUB, seed, 1.0).build()
        me = oaks.variant_mesh(
            f"shrub_{seed}", tree, SHRUB, seed, 1.0, oaks.bark_material_cached(), leaf
        )
        vc = collection(f"shrub_{seed}", src_parent, linked=False)
        vc.objects.link(bpy.data.objects.new(f"shrub_{seed}", me))
        variants.append(vc)
    rng = np.random.default_rng(61)
    x = L.HEDGE_X[0]
    k = 0
    while x < L.HEDGE_X[1]:
        if not (L.HEDGE_GAP[0] < x < L.HEDGE_GAP[1]):
            e = bpy.data.objects.new(f"shrub_{k}", None)
            e.instance_type = "COLLECTION"
            e.instance_collection = variants[k % 3]
            e.location = (
                x + rng.normal(0, 0.15),
                L.HEDGE_Y + rng.normal(0, 0.15),
                -0.03,
            )
            e.rotation_euler = (0, 0, rng.uniform(0, 6.3))
            s = rng.uniform(0.85, 1.15)
            e.scale = (s, s, s * rng.uniform(0.8, 1.0))
            col.objects.link(e)
            k += 1
        x += 1.1
    # A low front row between the tall shrubs, so the hedge has a full skirt down to the mulch.
    x = L.HEDGE_X[0] + 0.55
    while x < L.HEDGE_X[1]:
        if not (L.HEDGE_GAP[0] - 0.4 < x < L.HEDGE_GAP[1] + 0.4):
            e = bpy.data.objects.new(f"shrub_low_{k}", None)
            e.instance_type = "COLLECTION"
            e.instance_collection = variants[k % 3]
            e.location = (x + rng.normal(0, 0.12), L.HEDGE_Y - 0.45, -0.25)
            e.rotation_euler = (0, 0, rng.uniform(0, 6.3))
            s = rng.uniform(0.6, 0.8)
            e.scale = (s, s, s * 0.6)
            col.objects.link(e)
            k += 1
        x += 1.1
    print(f"[urban] hedge: {k} shrubs")
