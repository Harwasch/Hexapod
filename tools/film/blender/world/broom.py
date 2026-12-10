"""Scotch broom (Cytisus scoparius) clumps at the target positions, each flagged with pink tape.

A clump is a fan of upright, ridged green whips from a woody base, a few side whips each, sparse
tiny leaves and some yellow pea flowers along the upper stems. Every plant is its own object
(sharing one of a few meshes), with its flagging-tape object parented to it, so a pull can hide
both from its lift frame on: `set_pulled(plant_id, lift_frame)`.
"""

from __future__ import annotations

import math

import bpy
import numpy as np

from . import palette
from .grass import Builder, centreline, ribbon, tube
from .nodes import geo_group, group_input, new_material

UP = np.array([0.0, 0.0, 1.0])


def make_broom(name: str, seed: int, height: float = 0.9):
    rng = np.random.default_rng(seed)
    b = Builder()
    tips = []
    # A dense, vase-shaped mass of green whips: 40 to 64 stems from a woody crown.
    for _ in range(int(rng.integers(40, 64))):
        base = np.array([*rng.normal(0, 0.05, 2), -0.02])
        az = rng.uniform(0, 2 * math.pi)
        lean = math.radians(rng.uniform(4, 34))
        h = height * rng.uniform(0.55, 1.0)
        p, d, t = centreline(
            base,
            h,
            math.pi / 2 - lean,
            az,
            rng.uniform(-0.1, 0.25),
            9,
            wobble=0.02,
            rng=rng,
        )
        tube(b, p, d, t, rng.uniform(0.003, 0.0048), 1, rng.random(), sides=5, tip=0.35)
        tips.append((p, d))
        for _ in range(int(rng.integers(3, 8))):
            k = int(rng.integers(2, 8))
            sd = (
                d[k]
                + np.array(
                    [
                        math.cos(az + rng.uniform(-1.2, 1.2)),
                        math.sin(az + rng.uniform(-1.2, 1.2)),
                        0,
                    ]
                )
                * 0.5
            )
            sd /= np.linalg.norm(sd)
            el = math.asin(max(-1, min(1, sd[2])))
            sp, sdd, st = centreline(
                p[k],
                h * rng.uniform(0.25, 0.5),
                el,
                math.atan2(sd[1], sd[0]),
                rng.uniform(-0.3, 0.1),
                5,
                wobble=0.02,
                rng=rng,
            )
            tube(b, sp, sdd, st, 0.0018, 1, rng.random(), sides=4, tip=0.3)
            tips.append((sp, sdd))
    # Sparse tiny leaves, and yellow pea flowers in the upper half.
    for p, d in tips:
        n = len(p)
        for i in range(2, n - 1):
            if rng.random() < 0.45:
                az = rng.uniform(0, 2 * math.pi)
                lp, ld, lt = centreline(
                    p[i],
                    rng.uniform(0.008, 0.016),
                    math.radians(rng.uniform(10, 50)),
                    az,
                    0.3,
                    2,
                )
                ribbon(b, lp, ld, lt, 0.004, 0.0, 0, rng.random(), keel=0.1, taper=0.6)
            if i > n * 0.45 and rng.random() < 0.32:
                az = rng.uniform(0, 2 * math.pi)
                fb = p[i] + np.array([math.cos(az), math.sin(az), 0]) * 0.004
                # Banner petal standing up, keel and wings below it.
                bp, bd, bt = centreline(
                    fb, 0.014, math.radians(rng.uniform(40, 75)), az, -0.6, 3
                )
                ribbon(
                    b, bp, bd, bt, 0.016, 0.0, 2, rng.random(), keel=0.35, taper=0.25
                )
                kp, kd, kt = centreline(
                    fb, 0.013, math.radians(rng.uniform(-10, 20)), az, 0.2, 2
                )
                ribbon(b, kp, kd, kt, 0.009, 0.0, 2, rng.random(), keel=0.5, taper=0.4)
    return b.mesh(name), tips


def broom_material() -> bpy.types.Material:
    mat, t = new_material("broom")
    out = t.n("ShaderNodeOutputMaterial")
    part = t.n(
        "ShaderNodeAttribute", attribute_name="part", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    along = t.n(
        "ShaderNodeAttribute", attribute_name="along", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    brand = t.n(
        "ShaderNodeAttribute", attribute_name="brand", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    stem = t.mix(
        t.map_range(brand, 0.0, 1.0, 0.0, 0.35),
        palette.BROOM_STEM,
        palette.srgb("#5c7a2e"),
    )
    # Woody and brown at the base of the clump.
    stem = t.mix(t.map_range(along, 0.25, 0.0), stem, palette.srgb("#5a4a32"))
    is_flower = t.map_range(part, 1.5, 2.0)
    col = t.mix(is_flower, stem, palette.BROOM_FLOWER)
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": t.mix(is_flower, 0.4, 0.55, data_type="FLOAT"),
            "Specular IOR Level": 0.4,
        },
    )
    trans = t.n(
        "ShaderNodeBsdfTranslucent",
        {"Color": t.mix(1.0, col, (1.0, 0.9, 0.4, 1.0), blend="MULTIPLY")},
    )
    mix = t.n(
        "ShaderNodeMixShader",
        {"Fac": t.math("ADD", 0.18, t.math("MULTIPLY", is_flower, 0.25))},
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


def build(world, col: bpy.types.Collection, variants: int = 6) -> dict:
    mat = broom_material()
    fmat = flag_material()
    meshes = []
    for k in range(variants):
        me, tips = make_broom(f"broom_mesh_{k}", 500 + k)
        me.materials.append(mat)
        # Tie the tape on a tall stem, about two thirds up.
        rng = np.random.default_rng(900 + k)
        tall = sorted(tips, key=lambda pd: -pd[0][-1][2])[: max(1, len(tips) // 4)]
        p, _ = tall[int(rng.integers(0, len(tall)))]
        at = p[int(len(p) * 0.62)]
        fm = make_flag(f"flag_mesh_{k}", 700 + k, at)
        fm.materials.append(fmat)
        meshes.append((me, fm))
    flutter = flutter_group()
    plants = {}
    for i, t in enumerate(world.broom):
        me, fm = meshes[i % variants]
        pid = t["id"]
        ob = bpy.data.objects.new(f"broom_{pid}", me)
        ob.location = t["pos"]
        ob.rotation_euler = (0, 0, t["yaw"])
        ob.scale = (t["scale"],) * 3
        col.objects.link(ob)
        flag = bpy.data.objects.new(f"flag_{pid}", fm)
        flag.parent = ob
        col.objects.link(flag)
        mod = flag.modifiers.new("flutter", "NODES")
        mod.node_group = flutter
        ob["plant_id"] = pid
        plants[pid] = ob
    # Their positions as a point cloud: the grass thins under each clump (grass.py "Clearings").
    pts = bpy.data.meshes.new("broom_points")
    pts.from_pydata([tuple(t["pos"]) for t in world.broom], [], [])
    clearings = bpy.data.objects.new("broom_points", pts)
    col.objects.link(clearings)
    plants["_clearings"] = clearings
    print(f"[broom] {len(plants) - 1} plants, {variants} variants")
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
