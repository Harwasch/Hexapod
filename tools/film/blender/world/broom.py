"""French/Scotch broom (Genista monspessulana, Cytisus scoparius): the targets and the infestation.

Real broom is no row of identical bushes (BROOM_REFS.md). A plant here is one of a set of variant
meshes by size class (seedling, juvenile, mid, mature; infestation.py), form (upright, sprawling,
leaning) and health: a dense mass of fine, upright green switches branching from a woody crown,
a minority of dead grey stems low inside, black seed pods near the tips (the film is late
summer, past flowering) and only now and then a late yellow flower.

- The plan's targets (world.json "broom") are each their own object, sharing the variant meshes,
  so a pull can hide them from the lift frame (`set_pulled`). Only targets in the chase's rows
  carry pink flagging tape: the crew flags the current work zone, not the whole hillside.
- The rest of the infestation (infestation.place) and the forbs among it (forbs.py) are
  instanced from one point cloud each by geometry nodes: thousands of plants, a handful of meshes.
"""

from __future__ import annotations

import math

import bpy
import numpy as np

from . import forbs, infestation, palette, placement, scatter
from .grass import Builder, centreline, ribbon, tube
from .nodes import collection, geo_group, group_input, new_material

UP = np.array([0.0, 0.0, 1.0])

# The tape mesh was drawn for a plant at scale ~0.55; it keeps that size on any plant.
FLAG_SCALE = 0.55
# Parts (the "part" attribute): what the material colours each piece as.
TWIG, FLOWER, DEAD, POD, MAIN = 1, 2, 3, 4, 5

# Per class: nominal mesh height, main stems (from, to), branches per stem, twigs per branch,
# pod rate per twig.
CLASS_SHAPE = {
    0: (0.25, (2, 5), (1, 3), (0, 2), 0.0),
    1: (0.65, (26, 36), (5, 8), (3, 5), 0.25),
    2: (1.25, (60, 80), (7, 10), (4, 6), 0.35),
    3: (2.3, (110, 140), (8, 12), (4, 7), 0.4),
}
# Variant meshes per class: (form, dead fraction, flowering). Dead stems are a minority, and
# low and inside the bush (old stems the new growth overtopped).
VARIANTS = {
    0: [("upright", 0.0, False), ("lean", 0.0, False), ("sprawl", 0.0, False)],
    1: [
        ("upright", 0.0, False),
        ("sprawl", 0.05, False),
        ("lean", 0.0, True),
        ("upright", 0.1, False),
    ],
    2: [
        ("upright", 0.08, False),
        ("sprawl", 0.12, False),
        ("lean", 0.05, False),
        ("upright", 0.2, True),
    ],
    3: [
        ("upright", 0.1, False),
        ("sprawl", 0.15, False),
        ("lean", 0.1, False),
        ("upright", 0.28, False),
        ("sprawl", 0.08, True),
    ],
}


def _toward(d: np.ndarray, up: float) -> np.ndarray:
    """Direction `d` pulled toward vertical by `up` (0..1)."""
    v = d * (1 - up) + UP * up
    return v / np.linalg.norm(v)


def _rotate_off(d: np.ndarray, angle: float, spin: float) -> np.ndarray:
    """A direction `angle` off `d`, spun `spin` round it."""
    ref = np.array([1.0, 0.0, 0.0]) if abs(d[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    a = np.cross(d, ref)
    a /= np.linalg.norm(a)
    b = np.cross(d, a)
    v = d * math.cos(angle) + (a * math.cos(spin) + b * math.sin(spin)) * math.sin(
        angle
    )
    return v / np.linalg.norm(v)


def _stem(b, rng, base, direction, length, segs, radius, part, wobble=0.02):
    el = math.asin(max(-1.0, min(1.0, direction[2])))
    az = math.atan2(direction[1], direction[0])
    p, d, t = centreline(
        base, length, el, az, rng.uniform(-0.08, 0.12), segs, wobble=wobble, rng=rng
    )
    tube(
        b,
        p,
        d,
        t,
        radius,
        part,
        rng.random(),
        sides=3 if radius < 0.003 else 4,
        tip=0.35,
    )
    return p, d


def make_broom(
    name: str,
    seed: int,
    cls: int = 1,
    form: str = "upright",
    dead: float = 0.1,
    flowering: bool = False,
):
    """One plant at its class's nominal height (CLASS_SHAPE), base at the origin.

    Broom is a mass of fine, upright, ridged green switches: main stems from the root crown,
    each branching again and again into near-parallel twigs that crowd toward the top, so the
    bush reads dense and dark from any distance. No strap leaves (in late summer it is mostly
    green stem, the small leaves too fine to see); black pods near the twig tips.
    """
    rng = np.random.default_rng(seed)
    height, mains, branches, twigs, pod_p = CLASS_SHAPE[cls]
    thick = (height / 0.9) ** 0.5
    b = Builder()
    tips = []
    lean_to = rng.uniform(0, 2 * math.pi)
    crown_r = 0.03 + 0.05 * cls
    for _ in range(int(rng.integers(*mains))):
        a = rng.uniform(0, 2 * math.pi)
        rr = crown_r * math.sqrt(rng.random())
        base = np.array([math.cos(a) * rr, math.sin(a) * rr, -0.03])
        # Outer stems lean out the way they stand on the crown: a vase that rounds over.
        az = a + rng.normal(0, 0.35)
        if form == "lean":
            az = lean_to + rng.normal(0, 0.6)
        lean = {"upright": (4, 22), "sprawl": (18, 42), "lean": (12, 32)}[form]
        lean = math.radians(rng.uniform(*lean) * (0.5 + rr / crown_r))
        d0 = np.array(
            [
                math.cos(az) * math.sin(lean),
                math.sin(az) * math.sin(lean),
                math.cos(lean),
            ]
        )
        is_dead = rng.random() < dead
        L = height * (rng.uniform(0.3, 0.6) if is_dead else rng.uniform(0.6, 1.0))
        part = DEAD if is_dead else MAIN
        p, d = _stem(b, rng, base, d0, L, 8, rng.uniform(0.0045, 0.0065) * thick, part)
        if cls == 0:
            tips.append((p, d))
        # Branches from the upper two thirds, more of them higher up; then their twigs.
        for _ in range(int(rng.integers(branches[0], branches[1] + 1))):
            k = int(np.clip(round(8 * rng.uniform(0.2, 0.95) ** 0.7), 2, 7))
            bd = _toward(
                _rotate_off(
                    d[k], math.radians(rng.uniform(18, 38)), rng.uniform(0, 6.283)
                ),
                0.25,
            )
            remain = L * (1 - k / 8)
            bl = max(remain * rng.uniform(0.6, 1.05), 0.03)
            bp, bdd = _stem(
                b, rng, p[k], bd, bl, 5, 0.003 * thick, DEAD if is_dead else TWIG
            )
            if is_dead:
                continue
            tips.append((bp, bdd))
            for _ in range(int(rng.integers(twigs[0], twigs[1] + 1))):
                j = int(rng.integers(1, 5))
                td = _toward(
                    _rotate_off(
                        bdd[j], math.radians(rng.uniform(15, 35)), rng.uniform(0, 6.283)
                    ),
                    0.3,
                )
                tl = max(bl * (1 - j / 5) * rng.uniform(0.6, 1.1), 0.02)
                tp, tdd = _stem(b, rng, bp[j], td, tl, 3, 0.0022 * thick, TWIG)
                tips.append((tp, tdd))
    # Pods hang from the upper twigs (black, ripe: late summer); a few late flowers.
    for p, d in tips:
        n = len(p)
        for i in range(max(1, n - 3), n):
            if rng.random() < pod_p:
                az = rng.uniform(0, 2 * math.pi)
                pp, pd, pt = centreline(
                    p[i] + np.array([math.cos(az), math.sin(az), 0]) * 0.003,
                    rng.uniform(0.02, 0.04),
                    math.radians(rng.uniform(-70, -20)),
                    az,
                    rng.uniform(-0.3, 0.3),
                    3,
                )
                ribbon(
                    b,
                    pp,
                    pd,
                    pt,
                    0.007,
                    rng.uniform(-1, 1),
                    POD,
                    rng.random(),
                    keel=0.3,
                    taper=0.3,
                )
            if flowering and rng.random() < 0.03:
                az = rng.uniform(0, 2 * math.pi)
                fb = p[i] + np.array([math.cos(az), math.sin(az), 0]) * 0.004
                bp, bd, bt = centreline(
                    fb, 0.014, math.radians(rng.uniform(40, 75)), az, -0.6, 3
                )
                ribbon(
                    b,
                    bp,
                    bd,
                    bt,
                    0.016,
                    0.0,
                    FLOWER,
                    rng.random(),
                    keel=0.35,
                    taper=0.25,
                )
                kp, kd, kt = centreline(
                    fb, 0.013, math.radians(rng.uniform(-10, 20)), az, 0.2, 2
                )
                ribbon(
                    b, kp, kd, kt, 0.009, 0.0, FLOWER, rng.random(), keel=0.5, taper=0.4
                )
    return b.mesh(name), tips


def broom_material() -> bpy.types.Material:
    mat, t = new_material("broom")
    out = t.n("ShaderNodeOutputMaterial")

    def attr(name):
        return t.n(
            "ShaderNodeAttribute", attribute_name=name, attribute_type="GEOMETRY"
        ).outputs["Fac"]

    part = attr("part")
    along = attr("along")
    brand = attr("brand")

    def is_part(k):
        return t.math(
            "LESS_THAN", t.math("ABSOLUTE", t.math("SUBTRACT", part, float(k))), 0.5
        )

    # Each plant its own green, deep to olive (per instance); each switch a shade off it.
    rnd = t.n("ShaderNodeObjectInfo").outputs["Random"]
    green = t.mix(
        t.map_range(rnd, 0.0, 1.0), palette.srgb("#1f4512"), palette.srgb("#3f5a18")
    )
    green = t.mix(
        t.map_range(brand, 0.0, 1.0, 0.0, 0.3), green, palette.srgb("#4e6a1e")
    )
    # Main stems go woody brown only in their lowest fifth.
    base = t.math("MULTIPLY", is_part(MAIN), t.map_range(along, 0.2, 0.0))
    col = t.mix(base, green, palette.srgb("#4a3c28"))
    dead = t.mix(
        t.map_range(brand, 0.0, 1.0), palette.srgb("#5e574b"), palette.srgb("#7d7568")
    )
    col = t.mix(is_part(DEAD), col, dead)
    pod = t.mix(
        t.map_range(brand, 0.0, 1.0), palette.srgb("#120f0b"), palette.srgb("#2e2418")
    )
    col = t.mix(is_part(POD), col, pod)
    is_flower = is_part(FLOWER)
    col = t.mix(is_flower, col, palette.BROOM_FLOWER)
    living = t.math("SUBTRACT", 1.0, t.math("MAXIMUM", is_part(DEAD), is_part(POD)))
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": t.mix(living, 0.75, 0.5, data_type="FLOAT"),
            "Specular IOR Level": 0.35,
        },
    )
    trans = t.n(
        "ShaderNodeBsdfTranslucent",
        {"Color": t.mix(1.0, col, (0.9, 1.0, 0.45, 1.0), blend="MULTIPLY")},
    )
    mix = t.n(
        "ShaderNodeMixShader",
        {
            "Fac": t.math(
                "MULTIPLY",
                living,
                t.math("ADD", 0.08, t.math("MULTIPLY", is_flower, 0.25)),
            )
        },
    )
    t.link(bsdf.outputs[0], mix.inputs[1])
    t.link(trans.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return mat


def flag_material() -> bpy.types.Material:
    """Fluorescent pink flagging tape: thin, glossy, translucent plastic."""
    mat, t = new_material("flagging_tape")
    out = t.n("ShaderNodeOutputMaterial")
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": palette.FLAG_PINK,
            "Roughness": 0.32,
            "Specular IOR Level": 0.5,
            # Fluorescence: daylight UV re-emitted as pink, so the tape reads a touch hotter than lit.
            "Emission Color": palette.FLAG_PINK,
            "Emission Strength": 0.12,
        },
    )
    trans = t.n("ShaderNodeBsdfTranslucent", {"Color": palette.FLAG_PINK})
    mix = t.n("ShaderNodeMixShader", {"Fac": 0.35})
    t.link(bsdf.outputs[0], mix.inputs[1])
    t.link(trans.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return mat


def make_flag(name: str, seed: int, at: np.ndarray) -> bpy.types.Mesh:
    """A tape tied round a stem: a small loop, a knot, two tails that hang and twist."""
    rng = np.random.default_rng(seed)
    b = Builder()
    w = 0.024
    # The loop round the stem.
    ang = np.linspace(0, 2 * math.pi, 9)
    r = 0.009
    loop = at + np.stack([np.cos(ang) * r, np.sin(ang) * r, np.zeros_like(ang)], axis=1)
    d = np.gradient(loop, axis=0)
    t = np.zeros(len(loop))
    # Loop ribbon stands vertical: build it by hand (width along Z).
    v = []
    for p in loop:
        v += [p - UP * w / 2, p, p + UP * w / 2]
    v = np.array(v)
    f = []
    for i in range(len(loop) - 1):
        a = i * 3
        f += [[a, a + 3, a + 4, a + 1], [a + 1, a + 4, a + 5, a + 2]]
    b.add(v, np.array(f), 0, 0.0, t.repeat(3))
    # Two tails.
    for k in range(2):
        az = rng.uniform(0, 2 * math.pi)
        L = rng.uniform(0.18, 0.32)
        p, d, tt = centreline(
            at + np.array([math.cos(az) * r, math.sin(az) * r, 0]),
            L,
            math.radians(rng.uniform(-65, -35)),
            az,
            -0.4,
            10,
            wobble=0.05,
            rng=rng,
        )
        ribbon(b, p, d, tt, w, rng.uniform(-3, 3), 1, float(k), keel=0.04, taper=0.0)
    return b.mesh(name)


def flutter_group() -> bpy.types.NodeTree:
    """Tape tails flutter in the wind: displacement grows toward the tail ends, over scene time."""
    ng, t = geo_group("flag_flutter")
    group_input(ng, "Wind", "NodeSocketFloat", 1.0, 0.0, 10.0)
    gi = t.n("NodeGroupInput")
    go = t.n("NodeGroupOutput")
    along = t.n(
        "GeometryNodeInputNamedAttribute", {"Name": "along"}, data_type="FLOAT"
    ).outputs["Attribute"]
    part = t.n(
        "GeometryNodeInputNamedAttribute", {"Name": "part"}, data_type="FLOAT"
    ).outputs["Attribute"]
    time = t.n("GeometryNodeInputSceneTime").outputs["Seconds"]
    pos = t.n("GeometryNodeInputPosition").outputs[0]
    obj = t.n("GeometryNodeSelfObject")
    oi = t.n("GeometryNodeObjectInfo", transform_space="ORIGINAL")
    t.link(obj.outputs[0], oi.inputs["Object"])
    n = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": t.vmath("ADD", pos, oi.outputs["Location"]),
            "W": t.math("MULTIPLY", time, 2.4),
            "Scale": 6.0,
            "Detail": 2.0,
        },
        noise_dimensions="4D",
    )
    # Noise around zero plus a steady push downwind (the wind blows toward +x, a little south).
    disp = t.vmath(
        "ADD",
        t.vmath("SUBTRACT", n.outputs["Color"], (0.5, 0.5, 0.5)),
        (0.35, -0.14, 0.0),
    )
    amt = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", t.math("POWER", along, 1.6), part),
        t.math("MULTIPLY", gi.outputs["Wind"], 0.09),
    )
    off2 = t.vmath(
        "MULTIPLY",
        disp,
        t.n(
            "ShaderNodeCombineXYZ",
            {"X": amt, "Y": amt, "Z": t.math("MULTIPLY", amt, 0.5)},
        ).outputs[0],
    )
    sp = t.n("GeometryNodeSetPosition", {"Geometry": gi.outputs[0], "Offset": off2})
    t.link(sp.outputs[0], go.inputs[0])
    return ng


def _variant_meshes(mat, src: bpy.types.Collection) -> dict:
    """Every class's variant meshes, as source objects named in pick order."""
    out: dict[int, list] = {}
    idx = 0
    for cls, variants in VARIANTS.items():
        out[cls] = []
        for k, (form, dead, flowering) in enumerate(variants):
            me, tips = make_broom(
                f"broom_{infestation.CLASSES[cls]}_{k}",
                500 + 10 * cls + k,
                cls,
                form,
                dead,
                flowering,
            )
            me.materials.append(mat)
            ob = bpy.data.objects.new(f"bsrc_{idx:02d}", me)
            src.objects.link(ob)
            out[cls].append((idx, me, tips))
            idx += 1
    return out


def _flag_point(tips, seed: int) -> np.ndarray:
    """Tape tied round a tall living whip, about two thirds up."""
    rng = np.random.default_rng(seed)
    tall = sorted(tips, key=lambda pd: -pd[0][-1][2])[: max(1, len(tips) // 4)]
    p, _ = tall[int(rng.integers(0, len(tall)))]
    return p[int(len(p) * 0.62)]


def _points_object(name: str, col, xyz, attrs: dict) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(xyz))
    me.vertices.foreach_set("co", np.asarray(xyz, dtype=np.float32).ravel())
    for key, (kind, vals) in attrs.items():
        a = me.attributes.new(key, kind, "POINT")
        a.data.foreach_set("value", vals)
    ob = bpy.data.objects.new(name, me)
    col.objects.link(ob)
    return ob


def _instance(ob: bpy.types.Object, sources: bpy.types.Collection) -> None:
    mod = ob.modifiers.new("instances", "NODES")
    ng = scatter.instancer_group()
    mod.node_group = ng
    ident = next(
        i.identifier
        for i in ng.interface.items_tree
        if i.item_type == "SOCKET" and i.name == "Sources"
    )
    mod[ident] = sources


def work_rows(world, n: int = 3) -> set[int]:
    """Rows of the current work zone (the chase's): the first `n` the robot walks."""
    return set(range(n))


def build(world, tl, col: bpy.types.Collection, src_parent, lay=None) -> dict:
    mat = broom_material()
    fmat = flag_material()
    src = collection("broom_sources", src_parent, linked=False)
    meshes = _variant_meshes(mat, src)
    flutter = flutter_group()
    rows = np.asarray(world.rows) if world.rows else None
    flag_rows = work_rows(world)
    plants: dict = {}
    flags = 0
    flag_meshes: dict[int, bpy.types.Mesh] = {}
    for i, t in enumerate(world.broom):
        pid = t["id"]
        rng = np.random.default_rng(10_000 + i)
        _x, y = t["pos"][:2]
        row = int(np.argmin(np.abs(rows - y))) if rows is not None else 0
        # The plan's own sizes (plan.ts: seedlings to waist-high regrowth, by patch).
        h = 0.9 * t["scale"]
        cls = 0 if h < 0.3 else 1 if h < 0.8 else 2
        idx, me, tips = meshes[cls][int(rng.integers(0, len(meshes[cls])))]
        s = h / CLASS_SHAPE[cls][0]
        ob = bpy.data.objects.new(f"broom_{pid}", me)
        ob.location = t["pos"]
        ob.rotation_euler = (0, 0, t["yaw"])
        ob.scale = (s,) * 3
        col.objects.link(ob)
        ob["plant_id"] = pid
        plants[pid] = ob
        if row in flag_rows:
            fm = flag_meshes.get(idx)
            if fm is None:
                fm = make_flag(f"flag_mesh_{idx}", 700 + idx, np.zeros(3))
                fm.materials.append(fmat)
                flag_meshes[idx] = fm
            flag = bpy.data.objects.new(f"flag_{pid}", fm)
            flag.parent = ob
            # Tied on at the same place on the mesh; the tape keeps its real size.
            flag.location = _flag_point(tips, 900 + idx)
            flag.scale = (FLAG_SCALE / s,) * 3
            col.objects.link(flag)
            flag.modifiers.new("flutter", "NODES").node_group = flutter
            flags += 1

    # The rest of the infestation: one instanced point cloud.
    ctx, lay = placement.context(world, tl, lay)
    p = infestation.place(ctx)
    z = world.terrain.sample(p.xy[:, 0], p.xy[:, 1]) - 0.03
    rng = np.random.default_rng(4243)
    pick = np.zeros(len(p), dtype=np.int32)
    scale = np.zeros(len(p), dtype=np.float32)
    for cls, ms in meshes.items():
        m = p.cls == cls
        pick[m] = [ms[k][0] for k in rng.integers(0, len(ms), int(m.sum()))]
        scale[m] = p.height[m] / CLASS_SHAPE[cls][0]
    pts = np.column_stack([p.xy, z])
    cloud = _points_object(
        "broom_infestation",
        col,
        pts,
        {
            "pick": ("INT", pick),
            "scale": ("FLOAT", scale),
            "yaw": ("FLOAT", p.yaw.astype(np.float32)),
        },
    )
    _instance(cloud, src)
    plants["_infestation"] = cloud

    # Forbs among the grass, near the work.
    fsrc = collection("forb_sources", src_parent, linked=False)
    n_forb = forbs.sources(fsrc)
    fp = infestation.forbs(ctx, *placement.forb_area(world))
    fz = world.terrain.sample(fp.xy[:, 0], fp.xy[:, 1]) - 0.02
    fpick = forbs.pick(fp.cls, n_forb, np.random.default_rng(77))
    fscale = (
        fp.height / np.array([h[1] for h in infestation.FORB_HEIGHTS])[fp.cls]
    ).astype(np.float32)
    fcloud = _points_object(
        "forbs",
        col,
        np.column_stack([fp.xy, fz]),
        {
            "pick": ("INT", fpick),
            "scale": ("FLOAT", fscale),
            "yaw": ("FLOAT", fp.yaw.astype(np.float32)),
        },
    )
    _instance(fcloud, fsrc)
    plants["_forbs"] = fcloud

    # Where the grass thins (grass.py "Clearings"): under every target and every non-seedling.
    big = p.cls >= 1
    clear = np.concatenate(
        [np.array([t["pos"] for t in world.broom]).reshape(-1, 3), pts[big]]
    )
    plants["_clearings"] = _points_object("broom_points", col, clear, {})
    plants["_layout"] = lay
    counts = np.bincount(p.cls, minlength=4)
    print(
        f"[broom] {len(world.broom)} targets ({flags} flagged, rows {sorted(flag_rows)}), "
        f"{len(p)} more plants {dict(zip(infestation.CLASSES, counts.tolist()))}, "
        f"{len(fp)} forbs {np.bincount(fp.cls, minlength=3).tolist()}"
    )
    return plants


def set_pulled(plant: bpy.types.Object, lift_frame: int) -> None:
    """Visibility hook: the plant and its tape are shown up to lift_frame - 1, hidden from lift_frame."""
    for ob in [plant, *plant.children]:
        for frame, hidden in ((lift_frame - 1, False), (lift_frame, True)):
            ob.hide_render = hidden
            ob.hide_viewport = hidden
            ob.keyframe_insert("hide_render", frame=frame)
            ob.keyframe_insert("hide_viewport", frame=frame)
        ob.hide_render = False
        ob.hide_viewport = False
        if ob.animation_data and ob.animation_data.action:
            for fc in ob.animation_data.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "CONSTANT"
