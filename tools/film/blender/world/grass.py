"""Dry annual grassland: wild oats, ripgut brome and foxtail barley over last year's thatch.

Tufts are grown in Python (each a clump of keeled, curling dry blades plus seed stems with their
heads), then scattered by geometry nodes over the terrain at the base density lod.py baked. Per
frame, nodes keep what the active camera needs (stable per-tuft random against density ratio,
grown in by scale, so nothing pops), widen far tufts so their coverage holds, and tilt every tuft
with a travelling gust field over scene time (wind).
"""

from __future__ import annotations

import math

import bpy
import numpy as np

from . import albedo, fielddetail, lod, palette
from .nodes import Tree, geo_group, group_input, new_material

UP = np.array([0.0, 0.0, 1.0])


class Builder:
    """Accumulate ribbons and tubes into one mesh with per-vertex part / blade / along attributes."""

    def __init__(self):
        self.verts: list[np.ndarray] = []
        self.faces: list[np.ndarray] = []
        self.part: list[np.ndarray] = []
        self.brand: list[np.ndarray] = []
        self.along: list[np.ndarray] = []
        self.n = 0

    def add(
        self, v: np.ndarray, f: np.ndarray, part: int, brand: float, along: np.ndarray
    ):
        self.verts.append(v)
        self.faces.append(f + self.n)
        self.part.append(np.full(len(v), part, dtype=np.float32))
        self.brand.append(np.full(len(v), brand, dtype=np.float32))
        self.along.append(along.astype(np.float32))
        self.n += len(v)

    def mesh(self, name: str) -> bpy.types.Mesh:
        v = np.concatenate(self.verts)
        f = np.concatenate(self.faces)
        me = bpy.data.meshes.new(name)
        me.vertices.add(len(v))
        me.vertices.foreach_set("co", v.astype(np.float32).ravel())
        if f.shape[1] == 4:
            me.loops.add(f.size)
            me.loops.foreach_set("vertex_index", f.astype(np.int32).ravel())
            me.polygons.add(len(f))
            me.polygons.foreach_set(
                "loop_start", (np.arange(len(f)) * 4).astype(np.int32)
            )
        me.polygons.foreach_set("use_smooth", np.ones(len(f), dtype=bool))
        me.update(calc_edges=True)
        for name_, arr in (
            ("part", self.part),
            ("brand", self.brand),
            ("along", self.along),
        ):
            a = me.attributes.new(name_, "FLOAT", "POINT")
            a.data.foreach_set("value", np.concatenate(arr))
        return me


def centreline(base, length, elev, azim, curl, n, curl_pow=1.6, wobble=0.0, rng=None):
    """Points along a stem that starts at `elev` above horizontal and bends down by `curl` rad."""
    t = np.linspace(0, 1, n + 1)
    e = elev - curl * t**curl_pow
    if wobble and rng is not None:
        e = e + np.cumsum(rng.normal(0, wobble, n + 1))
    a = azim + (
        np.cumsum(rng.normal(0, wobble * 0.7, n + 1))
        if wobble and rng is not None
        else 0
    )
    d = np.stack([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)], axis=1)
    ds = length / n
    p = np.vstack([np.zeros(3), np.cumsum(d[:-1] * ds, axis=0)]) + base
    return p, d, t


def ribbon(b: Builder, p, d, t, width, twist, part, brand, keel=0.18, taper=0.8):
    """A keeled blade: three vertices across (edge, raised midrib, edge), pointed tip."""
    n = len(p)
    side0 = np.cross(d[0], UP)
    if np.linalg.norm(side0) < 1e-6:
        side0 = np.array([1.0, 0.0, 0.0])
    side0 /= np.linalg.norm(side0)
    verts = []
    for i in range(n):
        ang = twist * t[i]
        di = d[i] / np.linalg.norm(d[i])
        s = side0 - di * np.dot(side0, di)
        s /= max(np.linalg.norm(s), 1e-9)
        nrm = np.cross(di, s)
        s2 = s * math.cos(ang) + nrm * math.sin(ang)
        n2 = np.cross(di, s2)
        w = width * (1 - t[i] ** 1.4) ** taper * (0.75 + 0.25 * min(1.0, t[i] * 6))
        w = max(w, width * 0.02)
        verts += [p[i] - s2 * w / 2, p[i] + n2 * w * keel, p[i] + s2 * w / 2]
    v = np.array(verts)
    f = []
    for i in range(n - 1):
        a = i * 3
        f += [[a, a + 3, a + 4, a + 1], [a + 1, a + 4, a + 5, a + 2]]
    b.add(v, np.array(f), part, brand, np.repeat(t, 3))


def tube(b: Builder, p, d, t, radius, part, brand, sides=3, tip=0.5):
    n = len(p)
    ref = np.array([1.0, 0.0, 0.0]) if abs(d[0][0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    verts = []
    for i in range(n):
        di = d[i] / np.linalg.norm(d[i])
        s = np.cross(di, ref)
        s /= max(np.linalg.norm(s), 1e-9)
        u = np.cross(di, s)
        r = radius * (1 - (1 - tip) * t[i])
        for k in range(sides):
            a = 2 * math.pi * k / sides
            verts.append(p[i] + (s * math.cos(a) + u * math.sin(a)) * r)
    v = np.array(verts)
    f = []
    for i in range(n - 1):
        for k in range(sides):
            a, c = i * sides + k, i * sides + (k + 1) % sides
            f.append([a, c, c + sides, a + sides])
    b.add(v, np.array(f), part, brand, np.repeat(t, sides))


def leaf(b: Builder, rng, base, length, lean_deg, curl, width):
    azim = rng.uniform(0, 2 * math.pi)
    elev = math.radians(90 - lean_deg)
    p, d, t = centreline(base, length, elev, azim, curl, 7, wobble=0.04, rng=rng)
    ribbon(b, p, d, t, width, rng.uniform(-2.5, 2.5), 0, rng.random())


def oat_spikelet(b: Builder, rng, at, hang_az, brand):
    """Wild oat: a pendant spikelet of two papery glumes and a bent awn."""
    L = rng.uniform(0.018, 0.026)
    for side in (-1, 1):
        az = hang_az + side * 0.35
        p, d, t = centreline(at, L, math.radians(-70), az, -0.5, 3)
        ribbon(
            b,
            p,
            d,
            t,
            rng.uniform(0.004, 0.0055),
            side * 0.6,
            2,
            brand,
            keel=0.35,
            taper=0.5,
        )
    p, d, t = centreline(
        at + np.array([0, 0, -L * 0.6]),
        rng.uniform(0.025, 0.035),
        math.radians(-40),
        hang_az + 1.2,
        1.4,
        3,
    )
    ribbon(b, p, d, t, 0.0008, 0.0, 3, brand, keel=0.0, taper=0.2)


def brome_spikelet(b: Builder, rng, at, az, brand):
    """Ripgut brome: long, narrow, nodding, with awns as long again."""
    L = rng.uniform(0.025, 0.04)
    p, d, t = centreline(at, L, math.radians(-25), az, 0.6, 3)
    ribbon(b, p, d, t, 0.004, rng.uniform(-1, 1), 2, brand, keel=0.4, taper=0.4)
    tip = p[-1]
    p, d, t = centreline(
        tip, rng.uniform(0.03, 0.05), math.radians(-30), az + rng.normal(0, 0.3), 0.5, 3
    )
    ribbon(b, p, d, t, 0.0007, 0.0, 3, brand, keel=0.0, taper=0.2)


def culm(b: Builder, rng, base, height, kind, brand):
    """A seed stem: a thin three-sided tube that nods at the top, with its head."""
    azim = rng.uniform(0, 2 * math.pi)
    lean = math.radians(rng.uniform(2, 16))
    nod = {
        "oat": rng.uniform(0.15, 0.5),
        "brome": rng.uniform(0.4, 1.1),
        "barley": rng.uniform(0.0, 0.25),
    }[kind]
    p, d, t = centreline(
        base,
        height,
        math.pi / 2 - lean,
        azim,
        nod,
        10,
        curl_pow=3.0,
        wobble=0.012,
        rng=rng,
    )
    tube(b, p, d, t, rng.uniform(0.0011, 0.0016), 1, brand)
    # A stem leaf or two, sheathing the culm and flagging out.
    for _ in range(rng.integers(1, 3)):
        k = int(rng.integers(2, 6))
        lp, ld, lt = centreline(
            p[k],
            rng.uniform(0.06, 0.14),
            math.radians(rng.uniform(20, 55)),
            azim + rng.uniform(-2, 2),
            rng.uniform(0.6, 2.0),
            4,
        )
        ribbon(
            b,
            lp,
            ld,
            lt,
            rng.uniform(0.003, 0.005),
            rng.uniform(-2, 2),
            0,
            rng.random(),
        )
    top = p[-1]
    if kind == "oat":
        # A loose panicle: whorls of thin pedicels, each ending in a hanging spikelet.
        for j in range(int(rng.integers(5, 10))):
            k = 10 - int(j * 0.7)
            k = max(6, min(10, k))
            at = p[k]
            az = rng.uniform(0, 2 * math.pi)
            pl = rng.uniform(0.025, 0.06)
            pp, pd, pt = centreline(
                at, pl, math.radians(rng.uniform(10, 45)), az, 0.9, 3
            )
            ribbon(b, pp, pd, pt, 0.0008, 0.0, 1, brand, keel=0.0, taper=0.1)
            oat_spikelet(b, rng, pp[-1], az, brand)
    elif kind == "brome":
        side = azim + rng.uniform(-0.5, 0.5)
        for j in range(int(rng.integers(5, 9))):
            at = p[max(7, 10 - j // 2)] + rng.normal(0, 0.006, 3)
            brome_spikelet(b, rng, at, side + rng.normal(0, 0.5), brand)
    else:
        # Foxtail barley: a dense bristly spike, awns fanning up and out.
        head = rng.uniform(0.04, 0.07)
        hp, hd, ht = centreline(top, head, math.pi / 2 - lean - nod, azim, 0.2, 4)
        tube(b, hp, hd, ht, 0.0035, 2, brand, sides=4, tip=0.4)
        for k in range(int(rng.integers(14, 22))):
            q = hp[int(rng.integers(0, 4))]
            az = rng.uniform(0, 2 * math.pi)
            ap, ad, at_ = centreline(
                q,
                rng.uniform(0.03, 0.06),
                math.radians(rng.uniform(35, 75)),
                az,
                0.2,
                2,
            )
            ribbon(b, ap, ad, at_, 0.0006, 0.0, 3, brand, keel=0.0, taper=0.2)


TUFT_KINDS = [
    # name, weight, leaves, leaf length, culms, culm height, kind
    ("oat_a", 3, (7, 12), (0.1, 0.28), (2, 5), (0.38, 0.68), "oat"),
    ("oat_b", 3, (8, 12), (0.08, 0.24), (1, 3), (0.34, 0.6), "oat"),
    ("oat_c", 2, (6, 10), (0.12, 0.3), (3, 6), (0.42, 0.72), "oat"),
    ("brome_a", 3, (6, 10), (0.08, 0.2), (3, 6), (0.25, 0.45), "brome"),
    ("brome_b", 2, (5, 9), (0.08, 0.18), (2, 5), (0.28, 0.48), "brome"),
    ("barley_a", 2, (8, 14), (0.06, 0.18), (4, 8), (0.18, 0.38), "barley"),
    ("barley_b", 1, (8, 12), (0.06, 0.16), (3, 6), (0.2, 0.35), "barley"),
    ("thatch_a", 3, (12, 18), (0.12, 0.28), (0, 1), (0.25, 0.4), "oat"),
    ("thatch_b", 2, (10, 16), (0.1, 0.24), (0, 2), (0.22, 0.38), "brome"),
]


def make_tuft(
    name: str, seed: int, leaves, leaf_len, culms, culm_h, kind
) -> bpy.types.Mesh:
    rng = np.random.default_rng(seed)
    b = Builder()
    spread = 0.05
    flop = name.startswith("thatch")
    for _ in range(int(rng.integers(*leaves))):
        base = np.array([*rng.normal(0, spread, 2), 0.0])
        lean = rng.uniform(45, 85) if flop else rng.uniform(10, 70)
        leaf(
            b,
            rng,
            base,
            rng.uniform(*leaf_len),
            lean,
            rng.uniform(0.5, 3.5),
            rng.uniform(0.003, 0.0055),
        )
    for _ in range(int(rng.integers(culms[0], culms[1] + 1))):
        base = np.array([*rng.normal(0, spread * 0.6, 2), 0.0])
        culm(b, rng, base, rng.uniform(*culm_h), kind, rng.random())
    return b.mesh(name)


def material(
    walk: fielddetail.WalkMap | None = None, maps: dict | None = None
) -> bpy.types.Material:
    mat, t = new_material("grass")
    out = t.n("ShaderNodeOutputMaterial")
    part = t.n(
        "ShaderNodeAttribute", attribute_name="part", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    brand = t.n(
        "ShaderNodeAttribute", attribute_name="brand", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    along = t.n(
        "ShaderNodeAttribute", attribute_name="along", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    inst = t.n("ShaderNodeObjectInfo").outputs["Random"]
    geo = t.n("ShaderNodeNewGeometry")
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": geo.outputs["Position"]})
    xy = t.n(
        "ShaderNodeCombineXYZ", {"X": sep.outputs[0], "Y": sep.outputs[1]}
    ).outputs[0]
    patch = t.n(
        "ShaderNodeTexNoise", {"Vector": xy, "Scale": 0.045, "Detail": 3.0}
    ).outputs[0]
    drift = t.n(
        "ShaderNodeTexNoise", {"Vector": xy, "Scale": 0.4, "Detail": 2.0}
    ).outputs[0]

    # Pick each blade's colour: mostly straw and bleached, bronze in drifts, a little grey-green.
    pick = t.math(
        "FRACT",
        t.math(
            "ADD",
            t.math("MULTIPLY", inst, 0.55),
            t.math(
                "ADD", t.math("MULTIPLY", brand, 0.45), t.math("MULTIPLY", patch, 0.9)
            ),
        ),
    )
    ramp = t.n("ShaderNodeValToRGB", {"Fac": pick})
    cr = ramp.color_ramp
    cr.interpolation = "LINEAR"
    stops = [
        (0.0, palette.BLADE_STRAW),
        (0.34, palette.BLADE_BLEACH),
        (0.5, palette.BLADE_STRAW),
        (0.66, palette.BLADE_BRONZE),
        (0.8, palette.BLADE_STRAW),
        (0.9, palette.BLADE_GREYGREEN),
        (1.0, palette.BLADE_STRAW),
    ]
    cr.elements[0].position, cr.elements[0].color = stops[0]
    cr.elements[1].position, cr.elements[1].color = stops[-1]
    for pos, c in stops[1:-1]:
        e = cr.elements.new(pos)
        e.color = c
    col = ramp.outputs[0]
    # Small-scale brightness jitter so neighbouring tufts never match.
    col = t.mix(
        t.math("MULTIPLY", t.math("SUBTRACT", drift, 0.5), 0.6),
        col,
        (0.25, 0.2, 0.12, 1.0),
        blend="MULTIPLY",
    )
    # Darker, greyer toward the base of every blade (shade inside the tuft, old sheaths).
    col = t.mix(t.map_range(along, 0.35, 0.0, 0.0, 0.75), col, palette.BLADE_BASE)
    # Stems paler; seed heads and awns bleached, the brightest thing in the field.
    is_stem = t.map_range(part, 0.5, 1.5)
    col = t.mix(t.math("MULTIPLY", is_stem, 0.5), col, palette.BLADE_BLEACH)
    is_head = t.map_range(part, 1.5, 2.0)
    col = t.mix(t.math("MULTIPLY", is_head, 0.8), col, palette.SEED_HEAD)
    # The aerials' field detail (fielddetail.py), matched to the terrain under the tufts.
    dist = t.n("ShaderNodeCameraData").outputs["View Distance"]
    far = t.math(
        "MULTIPLY",
        t.map_range(dist, 25.0, 70.0, interp="SMOOTHSTEP"),
        t.map_range(dist, 600.0, 1500.0, 1.0, 0.0),
    )
    # The real place's colour, matched to the terrain's under the tufts (albedo.py).
    col = albedo.apply(
        t, col, xy, t.map_range(dist, 15.0, 60.0, interp="SMOOTHSTEP"), maps
    )
    col = fielddetail.apply(t, col, xy, far, walk, 0.3 if maps else 1.0)

    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {"Base Color": col, "Roughness": 0.58, "Specular IOR Level": 0.35},
    )
    # Light through dry blades turns warmer and deeper: the backlit glow of a golden field.
    trans_col = t.mix(1.0, col, (1.0, 0.78, 0.45, 1.0), blend="MULTIPLY")
    trans = t.n("ShaderNodeBsdfTranslucent", {"Color": trans_col})
    amount = t.math("ADD", 0.5, t.math("MULTIPLY", is_head, 0.2))
    mix = t.n("ShaderNodeMixShader", {"Fac": amount})
    t.link(bsdf.outputs[0], mix.inputs[1])
    t.link(trans.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return mat


def tufts(
    col: bpy.types.Collection,
    walk: fielddetail.WalkMap | None = None,
    maps: dict | None = None,
) -> list[bpy.types.Object]:
    mat = material(walk, maps)
    obs = []
    idx = 0
    for k, (name, weight, leaves, leaf_len, culms, culm_h, kind) in enumerate(
        TUFT_KINDS
    ):
        me = make_tuft(name, 1000 + k, leaves, leaf_len, culms, culm_h, kind)
        me.materials.append(mat)
        for _ in range(weight):
            ob = bpy.data.objects.new(f"tuft_{idx:02d}", me)
            col.objects.link(ob)
            obs.append(ob)
            idx += 1
    return obs


def _rand(t: Tree, dtype: str, lo, hi, seed: int, id_sock=None):
    node = t.n("FunctionNodeRandomValue", data_type=dtype)
    want = {
        "FLOAT": ("Min", "Max"),
        "INT": ("Min", "Max"),
        "FLOAT_VECTOR": ("Min", "Max"),
    }[dtype]
    socks = [s for s in node.inputs if s.enabled]
    named = {}
    for s in socks:
        named.setdefault(s.name, s)
    named[want[0]].default_value = lo
    named[want[1]].default_value = hi
    named["Seed"].default_value = seed
    if id_sock is not None:
        t.link(id_sock, named["ID"])
    out = next(s for s in node.outputs if s.enabled)
    return out


def scatter_group(n_tufts: int, cone_cos: float) -> bpy.types.NodeTree:
    ng, t = geo_group("grass_scatter")
    group_input(ng, "Terrain", "NodeSocketObject")
    group_input(ng, "Tufts", "NodeSocketCollection")
    group_input(ng, "Zoom", "NodeSocketFloat", 1.0, 0.01, 100.0)
    group_input(ng, "Cone Cos", "NodeSocketFloat", cone_cos, -1.0, 1.0)
    group_input(ng, "Wind", "NodeSocketFloat", 1.0, 0.0, 10.0)
    group_input(ng, "Robot", "NodeSocketObject")
    group_input(ng, "Robot Radius", "NodeSocketFloat", 0.0, 0.0, 5.0)
    group_input(ng, "Clearings", "NodeSocketObject")
    gi = t.n("NodeGroupInput")
    go = t.n("NodeGroupOutput")

    terr = t.n(
        "GeometryNodeObjectInfo",
        {"Object": gi.outputs["Terrain"]},
        transform_space="RELATIVE",
    )
    base_attr = t.n(
        "GeometryNodeInputNamedAttribute", {"Name": "grass_base"}, data_type="FLOAT"
    ).outputs["Attribute"]
    dist = t.n(
        "GeometryNodeDistributePointsOnFaces",
        {"Mesh": terr.outputs["Geometry"], "Density": base_attr, "Seed": 7},
        distribute_method="RANDOM",
    )
    # Keep the base density on the points (re-read after distribution, interpolated).
    pts = dist.outputs["Points"]

    cam = t.n("GeometryNodeInputActiveCamera")
    camo = t.n("GeometryNodeObjectInfo", transform_space="ORIGINAL")
    t.link(cam.outputs[0], camo.inputs["Object"])
    pos = t.n("GeometryNodeInputPosition").outputs[0]
    vec = t.vmath("SUBTRACT", pos, camo.outputs["Location"])
    d = t.vmath("LENGTH", vec, out=1)
    fwd = t.n(
        "FunctionNodeRotateVector",
        {"Vector": (0.0, 0.0, -1.0), "Rotation": camo.outputs["Rotation"]},
    ).outputs[0]
    cosang = t.vmath("DOT_PRODUCT", t.vmath("NORMALIZE", vec), fwd, out=1)
    cone = t.map_range(
        cosang, t.math("SUBTRACT", gi.outputs["Cone Cos"], 0.04), gi.outputs["Cone Cos"]
    )
    ring = t.map_range(d, lod.RING * 1.5, lod.RING)
    view = t.math("MAXIMUM", cone, ring)
    deff = t.math("MAXIMUM", t.math("MULTIPLY", d, gi.outputs["Zoom"]), 0.001)
    falloff = t.math(
        "MINIMUM", 1.0, t.math("POWER", t.math("DIVIDE", lod.R0, deff), lod.EXPONENT)
    )
    within = t.map_range(deff, lod.DMAX, lod.DMAX * lod.FADE, interp="SMOOTHSTEP")
    dens = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", t.math("MULTIPLY", falloff, lod.D0), view),
        within,
    )
    base_pt = t.n(
        "GeometryNodeInputNamedAttribute", {"Name": "grass_base"}, data_type="FLOAT"
    ).outputs["Attribute"]
    ratio = t.math("DIVIDE", dens, t.math("MAXIMUM", base_pt, 1e-4))
    r = _rand(t, "FLOAT", 0.0, 1.0, 3)
    margin = t.math("ADD", t.math("MULTIPLY", ratio, 0.18), 1e-4)
    grow = t.math("DIVIDE", t.math("SUBTRACT", ratio, r), margin, clamp=False)
    grow = t.math("MINIMUM", t.math("MAXIMUM", grow, 0.0), 1.0)
    # Clear the lens: nothing within 0.75 m of the camera, measured flat (the tall crop sees the
    # ground from about 1 m out, so a wider clearing showed as a bald patch).
    sep_v = t.n("ShaderNodeSeparateXYZ", {"Vector": vec})
    dxy = t.vmath(
        "LENGTH",
        t.n(
            "ShaderNodeCombineXYZ", {"X": sep_v.outputs[0], "Y": sep_v.outputs[1]}
        ).outputs[0],
        out=1,
    )
    clear = t.math("GREATER_THAN", dxy, 0.75)
    # Bare spots a metre or two across (gopher work, old cow pats, thin soil): no tufts at all.
    pos0 = t.n("GeometryNodeInputPosition").outputs[0]
    bare = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": t.vmath("ADD", pos0, (31.0, -17.0, 0.0)),
            "Scale": 0.42,
            "Detail": 3.0,
        },
    ).outputs[0]
    clear = t.math("MULTIPLY", clear, t.math("LESS_THAN", bare, 0.71))
    keep = t.math("MULTIPLY", t.math("GREATER_THAN", grow, 0.0), clear)
    drop = t.math("LESS_THAN", keep, 0.5)
    # Store what the instancing step needs, then drop the tufts this frame does not use.
    st_grow = t.n(
        "GeometryNodeStoreNamedAttribute",
        {"Geometry": pts, "Name": "grow", "Value": grow},
        data_type="FLOAT",
        domain="POINT",
    )
    st_dens = t.n(
        "GeometryNodeStoreNamedAttribute",
        {"Geometry": st_grow.outputs[0], "Name": "dens", "Value": dens},
        data_type="FLOAT",
        domain="POINT",
    )
    dele = t.n(
        "GeometryNodeDeleteGeometry",
        {"Geometry": st_dens.outputs[0], "Selection": drop},
        domain="POINT",
    )

    coll = t.n(
        "GeometryNodeCollectionInfo",
        {
            "Collection": gi.outputs["Tufts"],
            "Separate Children": True,
            "Reset Children": True,
        },
        transform_space="ORIGINAL",
    )
    idx = _rand(t, "INT", 0, n_tufts - 1, 5)
    yaw = _rand(t, "FLOAT", 0.0, 2 * math.pi, 9)
    tilt = _rand(t, "FLOAT_VECTOR", (-0.12, -0.12, 0.0), (0.12, 0.12, 0.0), 11)
    rot = t.vmath("ADD", tilt, t.n("ShaderNodeCombineXYZ", {"Z": yaw}).outputs[0])
    grow_a = t.n(
        "GeometryNodeInputNamedAttribute", {"Name": "grow"}, data_type="FLOAT"
    ).outputs["Attribute"]
    dens_a = t.n(
        "GeometryNodeInputNamedAttribute", {"Name": "dens"}, data_type="FLOAT"
    ).outputs["Attribute"]
    # Taller in some drifts, shorter on thin dry soil.
    hn = t.n(
        "ShaderNodeTexNoise", {"Vector": pos, "Scale": 0.06, "Detail": 2.0}
    ).outputs[0]
    height = t.map_range(hn, 0.3, 0.7, 0.65, 1.1)
    # And patch by patch, 2-6 m across: rank wild oats in one, grazed-short brome in the next.
    hp = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": t.vmath("ADD", pos, (-7.0, 23.0, 0.0)),
            "Scale": 0.28,
            "Detail": 2.0,
        },
    ).outputs[0]
    height = t.math("MULTIPLY", height, t.map_range(hp, 0.38, 0.62, 0.6, 1.3))
    s = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", _rand(t, "FLOAT", 0.75, 1.25, 13), height),
        grow_a,
    )
    # Far tufts drawn wider so the field's coverage holds as they thin out.
    widen = t.math(
        "MINIMUM",
        2.6,
        t.math(
            "MAXIMUM",
            1.0,
            t.math(
                "POWER", t.math("DIVIDE", lod.D0, t.math("MAXIMUM", dens_a, 1e-3)), 0.3
            ),
        ),
    )
    # Trampled where the robot stands.
    robo = t.n(
        "GeometryNodeObjectInfo",
        {"Object": gi.outputs["Robot"]},
        transform_space="ORIGINAL",
    )
    rv = t.vmath("SUBTRACT", pos, robo.outputs["Location"])
    rsep = t.n("ShaderNodeSeparateXYZ", {"Vector": rv})
    rxy = t.vmath(
        "LENGTH",
        t.n(
            "ShaderNodeCombineXYZ", {"X": rsep.outputs[0], "Y": rsep.outputs[1]}
        ).outputs[0],
        out=1,
    )
    trample = t.math(
        "SUBTRACT",
        1.0,
        t.math(
            "MULTIPLY",
            0.7,
            t.map_range(
                rxy,
                gi.outputs["Robot Radius"],
                t.math("MULTIPLY", gi.outputs["Robot Radius"], 0.6),
            ),
        ),
    )
    # Shorter just beyond the clearing, so the lens looks over the grass, not into it.
    lens = t.map_range(dxy, 0.75, 1.8, 0.62, 1.0)
    # Thinner and shorter under each broom clump (it shades the grass out), so the targets read.
    clr = t.n(
        "GeometryNodeObjectInfo",
        {"Object": gi.outputs["Clearings"]},
        transform_space="RELATIVE",
    )
    prox = t.n(
        "GeometryNodeProximity",
        {"Target": clr.outputs["Geometry"]},
        target_element="POINTS",
    )
    under = t.map_range(prox.outputs["Distance"], 0.2, 0.85, 0.3, 1.0)
    sz = t.math(
        "MULTIPLY", t.math("MULTIPLY", t.math("MULTIPLY", s, trample), lens), under
    )
    sxy = t.math("MULTIPLY", s, widen)
    scale = t.n("ShaderNodeCombineXYZ", {"X": sxy, "Y": sxy, "Z": sz}).outputs[0]
    inst = t.n(
        "GeometryNodeInstanceOnPoints",
        {
            "Points": dele.outputs[0],
            "Instance": coll.outputs[0],
            "Pick Instance": True,
            "Instance Index": idx,
            "Rotation": rot,
            "Scale": scale,
        },
    )

    # Wind: gusts travel downwind across the field; each tuft tilts about its base.
    time = t.n("GeometryNodeInputSceneTime").outputs["Seconds"]
    wind_dir = np.array([0.93, -0.37, 0.0])
    travel = t.vmath(
        "SCALE",
        t.n(
            "ShaderNodeCombineXYZ", {"X": float(wind_dir[0]), "Y": float(wind_dir[1])}
        ).outputs[0],
        None,
        None,
    )
    t.link(t.math("MULTIPLY", time, -2.2), travel.node.inputs["Scale"])
    gpos = t.vmath("ADD", pos, travel)
    gust = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": gpos,
            "W": t.math("MULTIPLY", time, 0.15),
            "Scale": 0.07,
            "Detail": 2.0,
        },
        noise_dimensions="4D",
    ).outputs[0]
    flut = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": pos,
            "W": t.math("MULTIPLY", time, 1.6),
            "Scale": 1.3,
            "Detail": 1.0,
        },
        noise_dimensions="4D",
    ).outputs[0]
    bend = t.math(
        "MULTIPLY",
        gi.outputs["Wind"],
        t.math("ADD", 0.04, t.math("MULTIPLY", t.map_range(gust, 0.35, 0.75), 0.2)),
    )
    flutter = t.math(
        "MULTIPLY",
        gi.outputs["Wind"],
        t.math("MULTIPLY", t.math("SUBTRACT", flut, 0.5), 0.12),
    )
    # Tilt toward the wind: rotate about (-wy, wx); flutter about the wind axis itself.
    rx = t.math(
        "ADD",
        t.math("MULTIPLY", bend, float(-wind_dir[1])),
        t.math("MULTIPLY", flutter, float(wind_dir[0])),
    )
    ry = t.math(
        "ADD",
        t.math("MULTIPLY", bend, float(wind_dir[0])),
        t.math("MULTIPLY", flutter, float(wind_dir[1])),
    )
    wrot = t.n("ShaderNodeCombineXYZ", {"X": rx, "Y": ry}).outputs[0]
    # Pivot on each tuft's own base (in world space; the default pivot would be the world origin).
    windn = t.n(
        "GeometryNodeRotateInstances",
        {
            "Instances": inst.outputs[0],
            "Rotation": wrot,
            "Pivot Point": pos,
            "Local Space": False,
        },
    )
    t.link(windn.outputs[0], go.inputs[0])
    return ng


def build(
    terrain: bpy.types.Object,
    samples: list[dict],
    col: bpy.types.Collection,
    src_col: bpy.types.Collection,
    walk: fielddetail.WalkMap | None = None,
    maps: dict | None = None,
) -> bpy.types.Object:
    obs = tufts(src_col, walk, maps)
    ng = scatter_group(len(obs), lod.max_cone_cos(samples))
    me = bpy.data.meshes.new("grass")
    ob = bpy.data.objects.new("grass", me)
    col.objects.link(ob)
    mod = ob.modifiers.new("scatter", "NODES")
    mod.node_group = ng
    ids = {
        item.name: item.identifier
        for item in ng.interface.items_tree
        if item.item_type == "SOCKET" and item.in_out == "INPUT"
    }
    mod[ids["Terrain"]] = terrain
    mod[ids["Tufts"]] = src_col
    ob["socket_ids"] = ids
    return ob


def set_input(ob: bpy.types.Object, name: str, value) -> None:
    mod = ob.modifiers["scatter"]
    mod[ob["socket_ids"][name]] = value
