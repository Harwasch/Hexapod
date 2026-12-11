"""Generic litter, modelled at real size with no logos or brand colours.

A crushed 355 ml aluminium can (66 x 122 mm), a 500 ml water bottle (65 x 205 mm), a crumpled
foil-lined snack wrapper, a 12 oz paper cup and cigarette butts (filter 8 mm across).
"""

from __future__ import annotations

import math

import bpy
import numpy as np
from world.nodes import new_material
from world.palette import srgb

from . import layout as L
from . import materials as M


def lathe(name, profile, segs=40, cap_bottom=True, cap_top=True) -> bpy.types.Mesh:
    """A surface of revolution about z from (radius, z) points, bottom to top."""
    verts, faces = [], []
    for r, z in profile:
        for k in range(segs):
            a = 2 * math.pi * k / segs
            verts.append((r * math.cos(a), r * math.sin(a), z))
    for j in range(len(profile) - 1):
        for k in range(segs):
            a, b = j * segs + k, j * segs + (k + 1) % segs
            faces.append((a, b, b + segs, a + segs))
    if cap_bottom:
        faces.append(tuple(range(segs))[::-1])
    if cap_top:
        top = (len(profile) - 1) * segs
        faces.append(tuple(range(top, top + segs)))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    for p in me.polygons:
        p.use_smooth = True
    return me


def _noise3(p: np.ndarray, seed: int, freq: float) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.zeros_like(p)
    for axis in range(3):
        for _ in range(4):
            d = rng.normal(size=3)
            d /= np.linalg.norm(d)
            out[:, axis] += np.sin(
                freq * rng.uniform(0.7, 1.6) * (p @ d) + rng.uniform(0, 6.3)
            )
    return out / 4


def _deform(me, fn):
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = fn(co.reshape(-1, 3).astype(np.float64))
    me.vertices.foreach_set("co", co.astype(np.float32).ravel())
    me.update()


def _ob(name, me, col, loc=(0, 0, 0), rot=(0, 0, 0), parent=None):
    ob = bpy.data.objects.new(name, me)
    ob.location, ob.rotation_euler = loc, rot
    if parent is not None:
        ob.parent = parent
    col.objects.link(ob)
    return ob


def can_material():
    """Bare aluminium ends and a plain painted body (no artwork), scuffed through to metal."""
    mat, t = new_material("litter_can")
    out = t.n("ShaderNodeOutputMaterial")
    tc = t.n("ShaderNodeTexCoord").outputs["Object"]
    z = t.n("ShaderNodeSeparateXYZ", {"Vector": tc}).outputs[2]
    band = t.math(
        "MULTIPLY", t.math("GREATER_THAN", z, 0.012), t.math("LESS_THAN", z, 0.108)
    )
    n = t.n("ShaderNodeTexNoise", {"Vector": tc, "Scale": 90.0, "Detail": 6.0}).outputs[
        0
    ]
    scuff = t.map_range(n, 0.62, 0.7)
    paint = t.math("MULTIPLY", band, t.math("SUBTRACT", 1.0, scuff))
    col = t.mix(paint, srgb("#c9ccce"), srgb("#b23a2e"))
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Metallic": t.map_range(paint, 0, 1, 1.0, 0.2),
            "Roughness": t.map_range(paint, 0, 1, 0.22, 0.35),
            "Coat Weight": 0.3,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def crushed_can(col, name="can_crushed", seed=1):
    """A can stepped on: pinched flat across the middle, crumpled, the top rim bent."""
    prof = [(0.026, 0.0), (0.033, 0.006)] + [
        (0.033, 0.006 + 0.104 * j / 24) for j in range(1, 25)
    ]
    prof += [(0.03, 0.115), (0.027, 0.122)]
    me = lathe(name, prof, segs=48)

    def fn(co):
        z = co[:, 2] - 0.061
        pinch = 1 - 0.62 * np.exp(-((z / 0.035) ** 2))
        co[:, 1] *= pinch
        co[:, 0] *= 1 + 0.18 * np.exp(-((z / 0.035) ** 2))
        co += (
            0.0035
            * _noise3(co, seed, 160.0)
            * (0.4 + np.exp(-((z / 0.04) ** 2)))[:, None]
        )
        co[:, 2] *= 0.85 + 0.15 * np.cos(co[:, 0] * 30)
        return co

    _deform(me, fn)
    me.materials.append(can_material())
    return me


def bottle(col):
    """A 500 ml PET bottle: clear, ribbed, a plain pale label band and a blue cap, dented."""
    prof = [(0.0, 0.0), (0.026, 0.0), (0.0325, 0.006), (0.0325, 0.05)]
    prof += [(0.0325 - 0.0025 * (k % 2), 0.05 + 0.01 * k) for k in range(1, 7)]
    prof += [
        (0.0325, 0.12),
        (0.0325, 0.14),
        (0.026, 0.165),
        (0.016, 0.182),
        (0.0135, 0.188),
        (0.0135, 0.192),
    ]
    me = lathe("bottle", prof, segs=40, cap_bottom=False, cap_top=False)
    _deform(
        me, lambda co: co + 0.0025 * _noise3(co, 4, 60.0) * (co[:, 2] < 0.15)[:, None]
    )
    me.materials.append(
        M.plain("litter_pet", srgb("#e8f0f2"), rough=0.06, spec=0.5, transmission=0.95)
    )
    cap = lathe(
        "bottle_cap",
        [(0.0, 0.0), (0.0145, 0.0), (0.0145, 0.016), (0.0, 0.016)],
        segs=32,
    )
    cap.materials.append(M.plain("litter_cap", srgb("#2f6fb3"), rough=0.4))
    label = lathe(
        "bottle_label",
        [(0.0335, 0.075), (0.0335, 0.125)],
        segs=40,
        cap_bottom=False,
        cap_top=False,
    )
    label.materials.append(M.plain("litter_label", srgb("#cfe3ea"), rough=0.4))
    return me, cap, label


def wrapper(col):
    """A crumpled chip bag (20 x 13 cm flat): silver foil inside, a plain orange print outside, crimped ends."""
    nx, ny = 28, 18
    xs, ys = np.linspace(-0.1, 0.1, nx), np.linspace(-0.065, 0.065, ny)
    X, Y = np.meshgrid(xs, ys)
    co = np.stack([X.ravel(), Y.ravel(), np.zeros(X.size)], -1)
    co[:, 2] += 0.012 * _noise3(co, 9, 90.0)[:, 0] + 0.008 * np.cos(co[:, 1] * 30)
    co[:, 1] *= 1 - 0.5 * (np.abs(co[:, 0]) > 0.085)  # crimped seals at both ends
    co[:, 2] *= 1 + 1.5 * np.abs(co[:, 0]) / 0.1
    faces = [
        (j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i)
        for j in range(ny - 1)
        for i in range(nx - 1)
    ]
    me = bpy.data.meshes.new("wrapper")
    me.from_pydata(co.tolist(), [], faces)
    me.update()
    for p in me.polygons:
        p.use_smooth = True
    mat, t = new_material("litter_wrapper")
    out = t.n("ShaderNodeOutputMaterial")
    back = t.n("ShaderNodeNewGeometry").outputs["Backfacing"]
    tc = t.n("ShaderNodeTexCoord").outputs["Object"]
    stripe = t.math(
        "GREATER_THAN",
        t.math(
            "SINE",
            t.math(
                "MULTIPLY",
                t.n("ShaderNodeSeparateXYZ", {"Vector": tc}).outputs[1],
                140.0,
            ),
        ),
        0.6,
    )
    front = t.mix(stripe, srgb("#d8611c"), srgb("#f0c23a"))
    col_ = t.mix(back, front, srgb("#d0d2d4"))
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col_,
            "Metallic": t.map_range(back, 0, 1, 0.1, 1.0),
            "Roughness": t.map_range(back, 0, 1, 0.3, 0.18),
            "Coat Weight": 0.5,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    me.materials.append(mat)
    return me, None


def cup():
    """A 12 oz paper cup: kraft-white with a plain band, rolled rim, a slight crush."""
    prof = [(0.0, 0.0), (0.028, 0.0), (0.028, 0.004)] + [
        (0.028 + 0.014 * k / 10, 0.004 + 0.105 * k / 10) for k in range(1, 11)
    ]
    prof += [(0.0445, 0.111), (0.0435, 0.113)]
    me = lathe("cup", prof, segs=40, cap_bottom=False, cap_top=False)

    def squash(co):
        co[:, 1] *= 1.0 - 0.18 * np.clip(co[:, 2] / 0.11, 0, 1)
        return co + 0.0015 * _noise3(co, 13, 80.0)

    _deform(me, squash)
    mat, t = new_material("litter_cup")
    out = t.n("ShaderNodeOutputMaterial")
    z = t.n(
        "ShaderNodeSeparateXYZ", {"Vector": t.n("ShaderNodeTexCoord").outputs["Object"]}
    ).outputs[2]
    band = t.math(
        "MULTIPLY", t.math("GREATER_THAN", z, 0.04), t.math("LESS_THAN", z, 0.075)
    )
    c = t.mix(band, srgb("#eeeae0"), srgb("#3f7d6a"))
    bsdf = t.n("ShaderNodeBsdfPrincipled", {"Base Color": c, "Roughness": 0.55})
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    me.materials.append(mat)
    return me


def butt(seed: int) -> bpy.types.Mesh:
    """A smoked cigarette: 21 mm cork-patterned filter, a few mm of charred paper, bent."""
    rng = np.random.default_rng(seed)
    length = rng.uniform(0.024, 0.034)
    prof = (
        [(0.0, 0.0), (0.0039, 0.0)]
        + [(0.0039, length * k / 8) for k in range(1, 9)]
        + [(0.0, length)]
    )
    me = lathe(f"butt_{seed}", prof, segs=14)
    bend = rng.uniform(-6, 6)
    _deform(
        me,
        lambda co: (
            co + np.stack([bend * co[:, 2] ** 2, 0 * co[:, 2], 0 * co[:, 2]], -1)
        ),
    )
    mat, t = new_material("litter_butt")
    out = t.n("ShaderNodeOutputMaterial")
    z = t.n(
        "ShaderNodeSeparateXYZ", {"Vector": t.n("ShaderNodeTexCoord").outputs["Object"]}
    ).outputs[2]
    n = t.n(
        "ShaderNodeTexNoise",
        {"Vector": t.n("ShaderNodeTexCoord").outputs["Object"], "Scale": 900.0},
    ).outputs[0]
    cork = t.mix(t.map_range(n, 0.45, 0.6), srgb("#c98b45"), srgb("#e2b47a"))
    paper = t.mix(t.map_range(z, 0.021, 0.026), srgb("#e6e2d8"), srgb("#4a4642"))
    c = t.mix(t.math("GREATER_THAN", z, 0.021), cork, paper)
    bsdf = t.n("ShaderNodeBsdfPrincipled", {"Base Color": c, "Roughness": 0.8})
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    me.materials.append(mat)
    return me


def _lying(x, y, radius, lift=0.0):
    """Location of a body of `radius` lying on its side on the ground at (x, y)."""
    return (x, y, float(L.ground_z(x, y)) + radius + lift)


def build(col):
    """Litter on the ground. Returns the held can (unplaced) and the wrapper, the robot's targets."""
    held = _ob("litter_can_held", crushed_can(col, "can_held", seed=2), col)
    can2 = crushed_can(col, "can_gutter", seed=5)
    _ob(
        "litter_can_gutter",
        can2,
        col,
        loc=(*L.GUTTER_CAN, L.ROAD_Z + 0.03),
        rot=(math.pi / 2, 0.2, 0.9),
    )
    me, cap, label = bottle(col)
    loc = _lying(*L.BOTTLE, 0.0325, -0.012)
    b = _ob("litter_bottle", me, col, loc=loc, rot=(0.0, math.pi / 2 + 0.03, 0.4))
    _ob("litter_bottle_cap", cap, col, loc=(0, 0, 0.192), parent=b)
    _ob("litter_bottle_label", label, col, parent=b)
    wme, _ = wrapper(col)
    wz = float(L.ground_z(*L.WRAPPER)) + 0.01
    wrap = _ob(
        "litter_wrapper",
        wme,
        col,
        loc=(L.WRAPPER[0], L.WRAPPER[1], wz),
        rot=(0.15, -0.1, 0.7),
    )
    loc = _lying(*L.CUP, 0.036, -0.004)
    _ob("litter_cup", cup(), col, loc=loc, rot=(0.0, math.pi / 2 - 0.08, 2.3))
    for k, (x, y) in enumerate(L.BUTTS):
        z = float(L.ground_z(x, y)) + 0.0037
        _ob(
            f"litter_butt_{k}",
            butt(60 + k),
            col,
            loc=(x, y, z),
            rot=(math.pi / 2, 0.0, 0.7 + 1.9 * k),
        )
    return {"held": held, "wrapper": wrap}
