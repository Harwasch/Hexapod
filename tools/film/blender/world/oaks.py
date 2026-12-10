"""California oaks grown from a skeleton: valley oak, blue oak and a wide, lopsided valley oak.

A short, flared trunk forks low into a few heavy, crooked scaffold limbs; valley oak limbs reach
out at low angles and their twigs weep, blue oak limbs climb into a compact, rounder crown. Leaves
sit in clusters along the outer twigs only, so each limb carries its own leaf mass with gaps that
show the wood and the sky. Each variant is one realised mesh (wood + leaves); the hundreds of trees
in world.json are collection instances of a handful of variants, so memory stays flat.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import bpy
import numpy as np

from . import palette
from .nodes import collection, image, new_material

UP = np.array([0.0, 0.0, 1.0])


@dataclass
class Species:
    height: float  # total height at scale 1 (m)
    radius: float  # crown half-width (m)
    trunk: float  # trunk radius at breast height (m)
    fork: float  # height of the first fork (m)
    crown_base: float  # height of the crown's lowest leaves (m)
    masses: tuple[int, int]  # leaf masses round the rim
    mass_size: float  # a mass's radius over the crown radius
    flat: float  # a mass's height over its width (oak masses are flat-bottomed domes)
    droop: float  # how far rim masses hang below the middle (fraction of crown height)
    lopsided: float
    kink: float  # crookedness of the wood
    weep: float  # downward pull on outer twigs
    leaf_size: float
    leaf_len: float  # leaf length over width
    leaf_color: tuple
    cluster_leaves: tuple[int, int]


SPECIES = {
    # Valley oak: tall, broad, heavy limbs out to separate drooping masses; twigs weep.
    "valley": Species(
        14.0,
        8.0,
        0.48,
        2.4,
        3.2,
        (7, 10),
        0.36,
        0.75,
        0.16,
        0.2,
        0.55,
        0.35,
        0.11,
        1.8,
        palette.VALLEY_LEAF,
        (44, 64),
    ),
    # Blue oak: smaller, compact, rounder, blue-grey; a few crooked limbs.
    "blue": Species(
        9.5,
        5.0,
        0.3,
        1.6,
        2.2,
        (5, 7),
        0.44,
        0.82,
        0.06,
        0.18,
        0.75,
        0.1,
        0.08,
        1.6,
        palette.BLUE_LEAF,
        (50, 72),
    ),
    # A wide, lopsided valley oak grown out toward open ground.
    "wide": Species(
        12.0,
        9.5,
        0.52,
        2.1,
        2.8,
        (8, 11),
        0.32,
        0.7,
        0.2,
        0.42,
        0.5,
        0.4,
        0.11,
        1.8,
        palette.VALLEY_LEAF,
        (44, 64),
    ),
}


def _norm(v):
    return v / max(np.linalg.norm(v), 1e-9)


def _perp(d):
    a = np.array([1.0, 0.0, 0.0]) if abs(d[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    return _norm(np.cross(d, a))


class Tree:
    """Space colonisation inside an oak-shaped envelope.

    The envelope is a set of flat-bottomed leaf masses: a ring of them round the rim (hanging lower
    on a valley oak) and a few over the middle, lopsided toward one side. Attraction points fill the
    masses' outer shells; the wood grows from a short trunk toward them, so each big limb finds its
    own mass. Radii follow the pipe model back from the twigs.
    """

    STEP = 0.32

    def __init__(self, sp: Species, seed: int, detail: float = 1.0):
        self.sp = sp
        self.rng = np.random.default_rng(seed)
        self.detail = detail
        self.branches: list[tuple[np.ndarray, np.ndarray, int]] = []
        self.clusters: list[tuple[np.ndarray, np.ndarray]] = []

    def _masses(self):
        """Leaf masses set on a broad dome: a rim ring (hanging low on valley oaks), a ring
        higher up, and one to three on top. They overlap into one lumpy crown with gaps."""
        sp, rng = self.sp, self.rng
        lean = rng.uniform(0, 2 * math.pi)
        lean_v = np.array([math.cos(lean), math.sin(lean), 0.0])
        crown_h = sp.height - sp.crown_base
        zc = sp.crown_base + crown_h * 0.38
        up_r = crown_h * 0.62
        out = []

        def on_dome(az, el, scale):
            dirv = np.array([math.cos(az), math.sin(az), 0.0])
            side = 1 + sp.lopsided * max(0.0, float(dirv @ lean_v))
            h = sp.radius * side * math.cos(el)
            z = zc + (up_r if el > 0 else crown_h * 0.38) * math.sin(el)
            return np.array([dirv[0] * h, dirv[1] * h, z]) * np.array(
                [scale, scale, 1.0]
            ) + np.array([0, 0, 0]), side

        k = int(rng.integers(sp.masses[0], sp.masses[1] + 1))
        a0 = rng.uniform(0, 2 * math.pi)
        rings = [
            (k, -math.radians(25) * sp.droop / 0.16, 0.78),
            (max(3, k - 3), math.radians(38), 0.72),
            (int(rng.integers(1, 4)), math.radians(72), 0.6),
        ]
        for count, el, sc in rings:
            for j in range(count):
                az = (
                    a0
                    + 2 * math.pi * (j + 0.5 * (el > 0)) / count
                    + rng.normal(0, 0.25)
                )
                e = el + rng.normal(0, 0.12)
                c, side = on_dome(az, e, sc)
                r = (
                    sp.radius
                    * sp.mass_size
                    * rng.uniform(0.85, 1.2)
                    * (0.9 + 0.15 * side)
                )
                out.append((c, r))
        return out

    def _attractors(self, masses):
        sp, rng = self.sp, self.rng
        n = int(14000 * self.detail * (sp.radius / 8.0) ** 1.2)
        pts = []
        per = max(1, n // len(masses))
        for c, r in masses:
            u = rng.normal(0, 1, (per * 2, 3))
            u /= np.linalg.norm(u, axis=1, keepdims=True)
            # Mostly in the outer shell: leaves live where the light is.
            rad = r * (0.55 + 0.45 * rng.random(per * 2) ** 0.5)
            q = u * rad[:, None] * np.array([1.0, 1.0, sp.flat])
            q = q[q[:, 2] > -r * sp.flat * 0.35]  # flat bottoms
            pts.append(c + q[:per])
        return np.concatenate(pts)

    def build(self):
        from mathutils import Vector
        from mathutils.kdtree import KDTree

        sp, rng = self.sp, self.rng
        masses = self._masses()
        attr = self._attractors(masses)
        alive = np.ones(len(attr), dtype=bool)
        # Growth step: 0.32 m on a tree, finer on a shrub.
        step = (
            self.STEP
            * min(1.0, max(0.3, sp.height / 9.0))
            / max(self.detail, 0.35) ** 0.5
        )
        influence = 0.7 * sp.radius
        kill = 1.4 * step

        pos = [np.array([0.0, 0.0, -0.4])]
        parent = [-1]
        # The trunk: up to the fork, a little crooked.
        d = _norm(np.array([*rng.normal(0, 0.08, 2), 1.0]))
        while pos[-1][2] < sp.fork:
            d = _norm(d + np.array([*rng.normal(0, 0.06, 2), 0.0]))
            pos.append(pos[-1] + d * step)
            parent.append(len(pos) - 2)
        idle = 0
        for _ in range(400):
            if not alive.any() or idle > 25:
                break
            kd = KDTree(len(pos))
            for i, p in enumerate(pos):
                kd.insert(Vector(p), i)
            kd.balance()
            pull: dict[int, np.ndarray] = {}
            idx = np.nonzero(alive)[0]
            for ai in idx:
                _, ni, dist = kd.find(Vector(attr[ai]))
                if dist > influence:
                    continue
                v = (attr[ai] - pos[ni]) / max(dist, 1e-6)
                pull[ni] = pull.get(ni, 0) + v
            if not pull:
                # Nothing in reach yet: the trunk keeps climbing toward the crown (but never past it).
                idle += 1
                top = max(range(len(pos)), key=lambda i: pos[i][2])
                if pos[top][2] < sp.crown_base + 1.0:
                    pos.append(
                        pos[top] + _norm(np.array([*rng.normal(0, 0.1, 2), 1.0])) * step
                    )
                    parent.append(top)
                continue
            idle = 0
            new = []
            for ni, v in pull.items():
                g = _norm(v)
                p = pos[ni]
                outward = math.hypot(p[0], p[1]) / sp.radius
                g = _norm(
                    g
                    + rng.normal(0, sp.kink, 3) * 0.6
                    - np.array([0, 0, 1.0]) * sp.weep * outward**2 * 0.5
                )
                q = p + g * step
                pos.append(q)
                parent.append(ni)
                new.append(q)
            new = np.array(new)
            for q in new:
                dd = np.linalg.norm(attr[idx] - q, axis=1)
                alive[idx[dd < kill]] = False
        self._finish(np.array(pos), np.array(parent))
        return self

    def _finish(self, P, parent):
        sp = self.sp
        n = len(P)
        children = [[] for _ in range(n)]
        for i in range(1, n):
            children[parent[i]].append(i)
        # Pipe model from the twigs back to the trunk.
        r = np.full(n, 0.006)
        tips = np.zeros(n, dtype=int)
        for i in range(n - 1, -1, -1):
            if children[i]:
                r[i] = sum(r[c] ** 2.3 for c in children[i]) ** (1 / 2.3)
                tips[i] = sum(tips[c] for c in children[i])
            else:
                tips[i] = 1
        trunk_r = r[min(3, n - 1)]
        k = sp.trunk / max(trunk_r, 1e-6)
        # Scale the wood toward the species' trunk, more at the base than at the twigs.
        r = np.maximum(0.007, r * k ** np.clip(r / trunk_r, 0.25, 1.0))
        # Chains: follow the thickest child; every other child starts its own chain.
        stack = [0]
        while stack:
            start = stack.pop()
            chain = [parent[start]] if parent[start] >= 0 else []
            i = start
            while True:
                chain.append(i)
                cs = children[i]
                if not cs:
                    break
                cs = sorted(cs, key=lambda c: -r[c])
                stack.extend(cs[1:])
                i = cs[0]
            if len(chain) < 2:
                continue
            pts = P[chain].copy()
            # Smooth the zigzag of the growth steps, keep the ends.
            for _ in range(2):
                pts[1:-1] = pts[1:-1] * 0.5 + (pts[:-2] + pts[2:]) * 0.25
            rr = r[chain]
            rmax = rr[0] if chain[0] != 0 else sp.trunk * 1.1
            depth = (
                0
                if chain[0] == 0
                else 1
                if rmax > 0.14
                else 2
                if rmax > 0.05
                else 3
                if rmax > 0.02
                else 4
            )
            if depth == 4 and self.detail < 0.6:
                continue
            self.branches.append((pts, rr, depth))
        # Leaves on the twig wood: every node with a thin radius.
        leafy = np.nonzero(r < 0.03)[0]
        for i in leafy:
            p = P[i]
            out = _norm(np.array([p[0], p[1], max(p[2] - sp.height * 0.5, 0) + 0.5]))
            self.clusters.append((p, out))


def _tube_mesh(branches, sides_by_depth=(12, 9, 6, 4, 3), tile=0.8):
    V, F, UV = [], [], []
    n = 0
    for P, R, depth in branches:
        sides = sides_by_depth[min(depth, len(sides_by_depth) - 1)]
        sides = 12 if R[0] > 0.25 else 8 if R[0] > 0.1 else 5 if R[0] > 0.035 else 3
        if depth == 0:
            sides = 14
        d0 = _norm(P[1] - P[0])
        s = _perp(d0)
        rings = []
        arc = 0.0
        for i in range(len(P)):
            if i > 0:
                arc += float(np.linalg.norm(P[i] - P[i - 1]))
            di = _norm(P[min(i + 1, len(P) - 1)] - P[max(i - 1, 0)])
            s = _norm(s - di * np.dot(s, di))
            u = np.cross(di, s)
            r = R[min(i, len(R) - 1)]
            if depth == 0:
                z = P[i][2]
                r = r * (1 + 0.8 * math.exp(-max(z + 0.4, 0) / 0.45))
            reps = max(1, round(2 * math.pi * R[0] / tile))
            for k in range(sides + 1):
                a = 2 * math.pi * k / sides
                wob = 1 + (0.08 * math.sin(a * 3 + i) if depth == 0 else 0)
                rings.append(P[i] + (s * math.cos(a) + u * math.sin(a)) * r * wob)
                UV.append((k / sides * reps, arc / tile))
        m = sides + 1
        for i in range(len(P) - 1):
            for k in range(sides):
                a = n + i * m + k
                F.append((a, a + 1, a + 1 + m, a + m))
        V.extend(rings)
        n += len(rings)
    return np.array(V), np.array(F), np.array(UV)


def _leaf_mesh(clusters, sp: Species, rng, lobed: bool, grow: float = 1.0):
    """Leaves as folded diamonds (two triangles along the midrib), scattered round each cluster.

    A real crown carries hundreds of square metres of leaf; at the distances the film sees oaks
    (8 m and more) a lobed outline is below a pixel, so the budget goes into leaf count instead.
    """
    if not clusters:
        return (
            np.zeros((0, 3)),
            np.zeros((0, 3), dtype=np.int64),
            np.zeros(0, dtype=np.float32),
        )
    pos = np.array([c[0] for c in clusters])
    out = np.array([c[1] for c in clusters])
    counts = rng.integers(sp.cluster_leaves[0], sp.cluster_leaves[1] + 1, len(clusters))
    ci = np.repeat(np.arange(len(clusters)), counts)
    n = len(ci)
    spread = (0.24 if lobed else 0.34) * min(1.0, max(0.3, sp.radius / 5.0))
    c = pos[ci] + rng.normal(0, spread, (n, 3)) * np.array([1, 1, 0.7])
    nrm = out[ci] * 0.6 + UP * 0.5 + rng.normal(0, 0.6, (n, 3))
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)
    ref = rng.normal(0, 1, (n, 3))
    along = ref - nrm * np.sum(ref * nrm, axis=1, keepdims=True)
    along /= np.maximum(np.linalg.norm(along, axis=1, keepdims=True), 1e-9)
    across = np.cross(along, nrm)
    size = (sp.leaf_size * grow * rng.uniform(0.75, 1.25, n))[:, None]
    half_w = size / sp.leaf_len * 0.5
    fold = nrm * size * 0.12
    base = c
    tip = c + along * size
    # Midrib stays down, the blades lift: a shallow V that catches the light differently per side.
    left = c + along * size * 0.45 - across * half_w + fold
    right = c + along * size * 0.45 + across * half_w + fold
    V = np.stack([base, left, tip, right], axis=1).reshape(-1, 3)
    k = np.arange(n) * 4
    F = np.concatenate([np.stack([k, k + 1, k + 2], 1), np.stack([k, k + 2, k + 3], 1)])
    tint = np.repeat(rng.random(len(clusters))[ci], 4).astype(np.float32)
    return V, F, tint


def _mesh(name, V, polys, uv, mat_index, attrs):
    """One mesh from vertices, a list of face index arrays (any sizes), per-vertex UVs and attributes."""
    sizes = np.array([len(f) for f in polys], dtype=np.int32)
    loops = np.concatenate([np.asarray(f, dtype=np.int32) for f in polys])
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(V))
    me.vertices.foreach_set("co", V.astype(np.float32).ravel())
    me.loops.add(len(loops))
    me.loops.foreach_set("vertex_index", loops)
    me.polygons.add(len(polys))
    me.polygons.foreach_set(
        "loop_start", np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int32)
    )
    me.polygons.foreach_set("use_smooth", np.ones(len(polys), dtype=bool))
    me.polygons.foreach_set("material_index", mat_index.astype(np.int32))
    me.update(calc_edges=True)
    layer = me.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uv[loops].astype(np.float32).ravel())
    for k, v in attrs.items():
        a = me.attributes.new(k, "FLOAT", "POINT")
        a.data.foreach_set("value", v.astype(np.float32))
    return me


_BARK: dict = {}


def bark_material_cached() -> bpy.types.Material:
    """The bark material made by bark_material() (built once per scene)."""
    return _BARK["mat"]


def bark_material(assets: Path) -> bpy.types.Material:
    mat, t = new_material("oak_bark")
    root = assets / "bark_willow_02"
    out = t.n("ShaderNodeOutputMaterial")
    uv = t.n("ShaderNodeUVMap", uv_map="UVMap")
    diff = t.n(
        "ShaderNodeTexImage",
        {"Vector": uv.outputs[0]},
        image=image(root / "bark_willow_02_diff_2k.jpg"),
    )
    nor = t.n(
        "ShaderNodeTexImage",
        {"Vector": uv.outputs[0]},
        image=image(root / "bark_willow_02_nor_gl_2k.jpg", True),
    )
    rough = t.n(
        "ShaderNodeTexImage",
        {"Vector": uv.outputs[0]},
        image=image(root / "bark_willow_02_rough_2k.jpg", True),
    )
    # Oak bark is greyer than willow: desaturate toward the engine's bark grey.
    hsv = t.n(
        "ShaderNodeHueSaturation",
        {"Color": diff.outputs[0], "Saturation": 0.45, "Value": 1.15},
    )
    col = t.mix(0.35, hsv.outputs[0], palette.BARK_TINT, blend="MULTIPLY")
    nmap = t.n("ShaderNodeNormalMap", {"Color": nor.outputs[0], "Strength": 1.2})
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": rough.outputs[0],
            "Normal": nmap.outputs[0],
            "Specular IOR Level": 0.3,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    _BARK["mat"] = mat
    return mat


def leaf_material(name: str, color) -> bpy.types.Material:
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    tint = t.n(
        "ShaderNodeAttribute", attribute_name="tint", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    inst = t.n("ShaderNodeObjectInfo").outputs["Random"]
    hsv = t.n(
        "ShaderNodeHueSaturation",
        {
            "Color": color,
            "Hue": t.map_range(
                t.math("ADD", tint, t.math("MULTIPLY", inst, 0.6)), 0.0, 1.6, 0.47, 0.54
            ),
            "Value": t.map_range(t.math("ADD", tint, inst), 0.0, 2.0, 0.78, 1.22),
            "Saturation": t.map_range(inst, 0.0, 1.0, 0.85, 1.1),
        },
    )
    col = hsv.outputs[0]
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {"Base Color": col, "Roughness": 0.42, "Specular IOR Level": 0.45},
    )
    trans = t.n(
        "ShaderNodeBsdfTranslucent",
        {"Color": t.mix(1.0, col, (1.15, 1.25, 0.55, 1.0), blend="MULTIPLY")},
    )
    mix = t.n("ShaderNodeMixShader", {"Fac": 0.3})
    t.link(bsdf.outputs[0], mix.inputs[1])
    t.link(trans.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return mat


def variant_mesh(
    name: str, tree: Tree, sp: Species, seed: int, detail: float, bark, leaf
) -> bpy.types.Mesh:
    """One realised mesh: the wood (material 0) and the leaves (material 1)."""
    V, F, UV = _tube_mesh(tree.branches)
    LV, LF, LR = _leaf_mesh(
        tree.clusters,
        sp,
        np.random.default_rng(seed + 7),
        lobed=detail >= 0.6,
        grow=1.0 / detail**0.6,
    )
    nv = len(V)
    allV = np.concatenate([V, LV])
    polys = list(F) + list(LF + nv)
    uv = np.concatenate([UV, np.zeros((len(LV), 2))])
    mat_index = np.concatenate([np.zeros(len(F)), np.ones(len(LF))])
    tint = np.concatenate([np.zeros(nv), LR])
    me = _mesh(name, allV, polys, uv, mat_index, {"tint": tint})
    me.materials.append(bark)
    me.materials.append(leaf)
    print(
        f"[oaks] {name}: {len(tree.branches)} branches, {len(tree.clusters)} leaf clusters, {len(me.polygons)} faces"
    )
    return me


def make_variant(
    name: str, species: str, seed: int, detail: float, mats: dict
) -> bpy.types.Mesh:
    sp = SPECIES[species]
    tree = Tree(sp, seed, detail).build()
    return variant_mesh(name, tree, sp, seed, detail, mats["bark"], mats[species])


VARIANTS = {
    "valley": [(101, 1.0), (102, 1.0), (103, 1.0)],
    "blue": [(201, 1.0), (202, 1.0), (203, 1.0)],
    "wide": [(301, 1.0), (302, 1.0)],
}
FAR_VARIANTS = {"valley": [(111, 0.45)], "blue": [(211, 0.45)], "wide": [(311, 0.45)]}


def build(
    world,
    samples,
    assets: Path,
    col: bpy.types.Collection,
    src_parent: bpy.types.Collection,
    far_from: float = 380.0,
):
    mats = {
        "bark": bark_material(assets),
        "valley": leaf_material("oak_leaf_valley", palette.VALLEY_LEAF),
        "blue": leaf_material("oak_leaf_blue", palette.BLUE_LEAF),
    }
    mats["wide"] = mats["valley"]
    src = {}
    for tier, table in (("near", VARIANTS), ("far", FAR_VARIANTS)):
        for species, seeds in table.items():
            for seed, detail in seeds:
                name = f"oak_{species}_{tier}_{seed}"
                vc = collection(name, src_parent)
                me = make_variant(name, species, seed, detail, mats)
                ob = bpy.data.objects.new(name, me)
                vc.objects.link(ob)
                src.setdefault((species, tier), []).append(vc)
    cams = np.array([s["pos"] for s in samples]) if samples else np.zeros((1, 3))
    placed = []
    for i, o in enumerate(world.oaks):
        sp = o["species"] if o["species"] in SPECIES else "valley"
        p = np.array(o["pos"])
        near = float(np.min(np.linalg.norm(cams - p, axis=1))) < far_from
        choices = src[(sp, "near" if near else "far")]
        vc = choices[i % len(choices)]
        e = bpy.data.objects.new(f"oak_{i:04d}", None)
        e.instance_type = "COLLECTION"
        e.instance_collection = vc
        e.location = o["pos"]
        # Each tree its own build (world.json): wider or taller than its variant, leaning a little.
        from mathutils import Quaternion, Vector

        q = Quaternion(
            Vector(o.get("lean_axis", (1, 0, 0))).normalized(), o.get("lean", 0.0)
        ) @ Quaternion((0, 0, 1), o["yaw"])
        e.rotation_mode = "QUATERNION"
        e.rotation_quaternion = q
        s = o["scale"]
        e.scale = (
            s * o.get("wide", 1.0),
            s * o.get("wide", 1.0),
            s * o.get("tall", 1.0),
        )
        col.objects.link(e)
        placed.append(e)
    print(f"[oaks] placed {len(placed)} trees")
    return placed
