"""Forbs among the dry grass near the work: what else grows on a California rangeland in summer.

- tarweed (Hemizonia / Holocarpha, native): grey-green, sticky, branching, small yellow heads;
  it is the one thing in flower in late summer, in loose drifts;
- black mustard (Brassica nigra), dried: a pale straw skeleton of upright racemes of slender pods,
  on disturbed ground (road and fence edges);
- Italian thistle, dried: brown spiny stems and round heads gone to seed.

Meshes are built with grass.py's Builder; infestation.forbs places them (clustered), broom.py
instances them. `cls` 0, 1, 2 index the kinds above.
"""

from __future__ import annotations

import math

import bpy
import numpy as np

from . import palette
from .grass import Builder, centreline, ribbon, tube
from .nodes import new_material

STEM, LEAF, HEAD, POD = 1, 0, 2, 4
# Variant meshes per kind; each at the top of its kind's height range (infestation.FORB_HEIGHTS).
VARIANTS = (3, 3, 2)
HEIGHTS = (0.6, 1.5, 0.9)


def _branch(b, rng, base, h, el, az, curl, part, r, segs=6):
    p, d, t = centreline(base, h, el, az, curl, segs, wobble=0.03, rng=rng)
    tube(b, p, d, t, r, part, rng.random(), sides=4, tip=0.4)
    return p, d


def tarweed(name: str, seed: int) -> bpy.types.Mesh:
    rng = np.random.default_rng(seed)
    b = Builder()
    h = HEIGHTS[0]
    for _ in range(int(rng.integers(2, 5))):
        az = rng.uniform(0, 2 * math.pi)
        p, _d = _branch(
            b,
            rng,
            np.zeros(3),
            h * rng.uniform(0.6, 1.0),
            math.radians(rng.uniform(62, 85)),
            az,
            0.1,
            STEM,
            0.0028,
        )
        for k in range(2, len(p)):
            for _ in range(int(rng.integers(1, 3))):
                baz = rng.uniform(0, 2 * math.pi)
                bp, _bd = _branch(
                    b,
                    rng,
                    p[k],
                    h * rng.uniform(0.12, 0.3),
                    math.radians(rng.uniform(25, 60)),
                    baz,
                    0.2,
                    STEM,
                    0.0014,
                    segs=3,
                )
                # Narrow grey-green leaves, and a yellow head on the tip.
                lp, ld, lt = centreline(
                    p[k], 0.03, math.radians(rng.uniform(-10, 30)), baz + 1.4, 0.4, 2
                )
                ribbon(
                    b, lp, ld, lt, 0.004, 0.0, LEAF, rng.random(), keel=0.1, taper=0.6
                )
                if rng.random() < 0.7:
                    hp, hd, ht = centreline(bp[-1], 0.006, math.pi / 2, baz, 0, 1)
                    tube(b, hp, hd, ht, 0.004, HEAD, rng.random(), sides=6, tip=1.6)
    return b.mesh(name)


def mustard(name: str, seed: int) -> bpy.types.Mesh:
    rng = np.random.default_rng(seed)
    b = Builder()
    h = HEIGHTS[1]
    p, _d = _branch(
        b,
        rng,
        np.zeros(3),
        h * rng.uniform(0.55, 0.7),
        math.radians(rng.uniform(78, 88)),
        rng.uniform(0, 6.28),
        0.05,
        STEM,
        0.005,
        segs=7,
    )
    for k in range(3, len(p)):
        for _ in range(int(rng.integers(1, 4))):
            az = rng.uniform(0, 2 * math.pi)
            bp, _bd = _branch(
                b,
                rng,
                p[k],
                h * rng.uniform(0.25, 0.45),
                math.radians(rng.uniform(55, 80)),
                az,
                -0.05,
                STEM,
                0.0018,
                segs=6,
            )
            # Siliques pressed close up the raceme.
            for j in range(2, len(bp)):
                for _ in range(2):
                    sp, sd, st = centreline(
                        bp[j],
                        rng.uniform(0.012, 0.02),
                        math.radians(rng.uniform(60, 85)),
                        rng.uniform(0, 6.28),
                        0.0,
                        2,
                    )
                    tube(b, sp, sd, st, 0.0012, POD, rng.random(), sides=3, tip=0.3)
    return b.mesh(name)


def thistle(name: str, seed: int) -> bpy.types.Mesh:
    rng = np.random.default_rng(seed)
    b = Builder()
    h = HEIGHTS[2]
    for _ in range(int(rng.integers(1, 3))):
        p, _d = _branch(
            b,
            rng,
            np.zeros(3),
            h * rng.uniform(0.6, 1.0),
            math.radians(rng.uniform(70, 88)),
            rng.uniform(0, 6.28),
            0.1,
            STEM,
            0.004,
        )
        for k in range(1, len(p)):
            az = rng.uniform(0, 2 * math.pi)
            # Spiny, lobed leaves (a wide ragged ribbon) low down; branches with heads up top.
            if k < len(p) - 2:
                lp, ld, lt = centreline(
                    p[k],
                    rng.uniform(0.05, 0.1),
                    math.radians(rng.uniform(-30, 20)),
                    az,
                    0.5,
                    3,
                )
                ribbon(
                    b,
                    lp,
                    ld,
                    lt,
                    0.02,
                    rng.uniform(-1, 1),
                    LEAF,
                    rng.random(),
                    keel=0.3,
                    taper=0.5,
                )
            if k >= len(p) - 3:
                bp, _bd = _branch(
                    b,
                    rng,
                    p[k],
                    h * rng.uniform(0.12, 0.25),
                    math.radians(rng.uniform(40, 70)),
                    az,
                    0.1,
                    STEM,
                    0.002,
                    segs=3,
                )
                hp, hd, ht = centreline(bp[-1], 0.018, math.pi / 2, az, 0, 2)
                tube(b, hp, hd, ht, 0.007, HEAD, rng.random(), sides=7, tip=1.5)
    return b.mesh(name)


def material(name: str, stem, leaf, head, pod) -> bpy.types.Material:
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")

    def attr(n):
        return t.n(
            "ShaderNodeAttribute", attribute_name=n, attribute_type="GEOMETRY"
        ).outputs["Fac"]

    part = attr("part")
    brand = attr("brand")

    def is_part(k):
        return t.math(
            "LESS_THAN", t.math("ABSOLUTE", t.math("SUBTRACT", part, float(k))), 0.5
        )

    rnd = t.n("ShaderNodeObjectInfo").outputs["Random"]
    col = t.mix(t.math("MULTIPLY", brand, 0.4), stem, palette.srgb("#8a7a5c"))
    col = t.mix(is_part(LEAF), col, leaf)
    col = t.mix(is_part(HEAD), col, head)
    col = t.mix(is_part(POD), col, pod)
    col = t.mix(t.map_range(rnd, 0, 1, 0.0, 0.3), col, palette.srgb("#6f6048"))
    bsdf = t.n("ShaderNodeBsdfPrincipled", {"Base Color": col, "Roughness": 0.7})
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def sources(col: bpy.types.Collection) -> list[int]:
    """Build every variant as a source object (named in pick order); returns the count per kind."""
    mats = [
        material(
            "forb_tarweed",
            palette.srgb("#6d7048"),
            palette.srgb("#7c8456"),
            palette.srgb("#d9b22a"),
            palette.srgb("#6d7048"),
        ),
        material(
            "forb_mustard",
            palette.srgb("#a8946b"),
            palette.srgb("#9b8a66"),
            palette.srgb("#a8946b"),
            palette.srgb("#8c7a58"),
        ),
        material(
            "forb_thistle",
            palette.srgb("#6a5640"),
            palette.srgb("#5d5039"),
            palette.srgb("#8b7b63"),
            palette.srgb("#6a5640"),
        ),
    ]
    makers = (tarweed, mustard, thistle)
    idx = 0
    for kind, (make, n) in enumerate(zip(makers, VARIANTS, strict=True)):
        for k in range(n):
            me = make(f"forb_{make.__name__}_{k}", 3000 + 10 * kind + k)
            me.materials.append(mats[kind])
            col.objects.link(bpy.data.objects.new(f"fsrc_{idx:02d}", me))
            idx += 1
    return list(VARIANTS)


def pick(cls: np.ndarray, counts: list[int], rng: np.random.Generator) -> np.ndarray:
    first = np.concatenate([[0], np.cumsum(counts)[:-1]])
    n = np.asarray(counts)[cls]
    return (first[cls] + np.floor(rng.random(len(cls)) * n)).astype(np.int32)
