"""The hillside: one mesh from the world heightfield out to distant ridges about 7 km away.

A single grid, 1 m cells over the work (inside +-130 m) growing 3.5 % per cell outward, so the
near ground has the detail the chase needs and the far ridges cost almost nothing. Outside the
heightfield, procedural ridges rise in tiers that the haze fades one behind another.
"""

from __future__ import annotations

from pathlib import Path

import bpy
import numpy as np

from . import albedo, fielddetail, lod, palette
from .data import Terrain, World
from .nodes import image, new_material
from .standin import fbm, smooth

FAR = 7000.0


def axis(
    core: float = 130.0, cell: float = 1.0, growth: float = 1.035, far: float = FAR
) -> np.ndarray:
    pos = [0.0]
    step = cell
    while pos[-1] < far:
        if pos[-1] >= core:
            step *= growth
        pos.append(pos[-1] + step)
    half = np.array(pos)
    return np.concatenate([-half[:0:-1], half])


def ridges(x: np.ndarray, y: np.ndarray, t: Terrain) -> np.ndarray:
    """Heightfield inside its extent; beyond, tiers of ridges that grow with distance."""
    x0, x1, y0, y1 = t.extent
    out_x = np.maximum(np.maximum(x0 - x, x - x1), 0)
    out_y = np.maximum(np.maximum(y0 - y, y - y1), 0)
    outside = np.hypot(out_x, out_y)
    base = t.sample(x, y)
    r = np.hypot(x, y)
    # Ridged noise: sharp crests, rounded valleys; bigger and higher with distance.
    n1 = 1 - np.abs(fbm(x * 0.0009 + 3.1, y * 0.0011 - 1.7, 5))
    n2 = 1 - np.abs(fbm(x * 0.0023 - 8.0, y * 0.0021 + 2.2, 4))
    amp = 60 + 380 * smooth(1400, 5200, r)
    rise = amp * (0.65 * n1**2 + 0.35 * n2**2) + 40 * smooth(1500, 6000, r)
    w = smooth(0, 700, outside)
    return base * (1 - 0.3 * w) + rise * w


def micro(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Hummocks the heightfield is too coarse to carry, at a scale the 1 m mesh can hold.

    (A 3 m cattle-terrace ripple was tried: where the cells grow past the core it aliased, and
    the raking sun drew it as brown smears across the aerial.)
    """
    return fbm(x * 0.12 + 1.3, y * 0.12 - 4.1, 3) * 0.14


def build_mesh(world: World, samples: list[dict]) -> bpy.types.Object:
    xs = axis()
    gx, gy = np.meshgrid(xs, xs)
    x = gx.ravel()
    y = gy.ravel()
    z = ridges(x, y, world.terrain)
    near = 1 - smooth(110, 130, np.maximum(np.abs(x), np.abs(y)))
    # Inside the swath the robot's feet plant on the timeline's heightfield: keep relief to +-3 cm.
    sw = world.swath or {}
    if sw:
        ox = np.maximum(np.maximum(sw["x0"] - x, x - sw["x1"]), 0)
        oy = np.maximum(np.maximum(sw["y0"] - y, y - sw["y1"]), 0)
        near = near * (0.25 + 0.75 * smooth(0, 6, np.hypot(ox, oy)))
    z = z + micro(x, y) * near
    n = len(xs)
    verts = np.stack([x, y, z], axis=1)

    i = np.arange(n - 1)
    a = (i[None, :] + i[:, None] * n).ravel()
    quads = np.stack([a, a + 1, a + n + 1, a + n], axis=1)

    me = bpy.data.meshes.new("terrain")
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.astype(np.float32).ravel())
    me.loops.add(quads.size)
    me.loops.foreach_set("vertex_index", quads.astype(np.int32).ravel())
    me.polygons.add(len(quads))
    me.polygons.foreach_set("loop_start", (np.arange(len(quads)) * 4).astype(np.int32))
    me.polygons.foreach_set("use_smooth", np.ones(len(quads), dtype=bool))
    me.update(calc_edges=True)
    me.validate()

    # Wetness from concavity at gully scale (12 m across): draws stay greener, as the oaks do.
    # Measured on the heightfield, not the 1 m mesh: the micro relief's hummocks and terraces
    # made a per-metre Laplacian noisy, and the far field came out in olive smears.
    e = 6.0
    t = world.terrain
    lap = (
        ridges(x + e, y, t)
        + ridges(x - e, y, t)
        + ridges(x, y + e, t)
        + ridges(x, y - e, t)
    ) / 4 - ridges(x, y, t)
    wet = smooth(0.05, 0.5, lap)

    base = lod.base_density(verts, samples)
    # Vertex area (quarter of each adjacent cell), for the scatter size estimate.
    dx = np.gradient(xs)
    area = (dx[None, :] * dx[:, None]).ravel()
    tufts = lod.report(verts, area, base)
    print(
        f"[terrain] {len(verts)} verts, grass base scatter ~{tufts / 1e6:.2f} M tufts"
    )

    for name, vals in (("grass_base", base), ("wet", wet)):
        attr = me.attributes.new(name, "FLOAT", "POINT")
        attr.data.foreach_set("value", vals.astype(np.float32))
    ob = bpy.data.objects.new("terrain", me)
    ob["grass_tufts_estimate"] = tufts
    return ob


def material(
    assets: Path,
    walk: fielddetail.WalkMap | None = None,
    maps: dict | None = None,
) -> bpy.types.Material:
    mat, t = new_material("terrain")
    soil = assets / "brown_mud_dry"
    out = t.n("ShaderNodeOutputMaterial")
    bsdf = t.n("ShaderNodeBsdfPrincipled")
    t.link(bsdf.outputs[0], out.inputs["Surface"])

    geo = t.n("ShaderNodeNewGeometry")
    tex = t.n("ShaderNodeTexCoord")
    cam = t.n("ShaderNodeCameraData")
    attr_wet = t.n(
        "ShaderNodeAttribute", attribute_name="wet", attribute_type="GEOMETRY"
    )
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": geo.outputs["Position"]})
    xy = t.n(
        "ShaderNodeCombineXYZ", {"X": sep.outputs[0], "Y": sep.outputs[1]}
    ).outputs[0]

    # Soil, at two scales blended by noise so the 2.5 m tile never repeats visibly.
    m1 = t.n(
        "ShaderNodeMapping", {"Vector": tex.outputs["Object"], "Scale": (0.4, 0.4, 0.4)}
    )
    m2 = t.n(
        "ShaderNodeMapping",
        {
            "Vector": tex.outputs["Object"],
            "Scale": (0.13, 0.13, 0.13),
            "Rotation": (0, 0, 0.7),
        },
    )
    diff = image(soil / "brown_mud_dry_diff_2k.jpg")
    nor = image(soil / "brown_mud_dry_nor_gl_2k.jpg", non_color=True)
    rough = image(soil / "brown_mud_dry_rough_2k.jpg", non_color=True)
    c1 = t.n("ShaderNodeTexImage", {"Vector": m1.outputs[0]}, image=diff)
    c2 = t.n("ShaderNodeTexImage", {"Vector": m2.outputs[0]}, image=diff)
    n1 = t.n("ShaderNodeTexImage", {"Vector": m1.outputs[0]}, image=nor)
    r1 = t.n("ShaderNodeTexImage", {"Vector": m1.outputs[0]}, image=rough)
    blend_noise = t.n(
        "ShaderNodeTexNoise", {"Vector": xy, "Scale": 0.15, "Detail": 3.0}
    )
    soil_col = t.mix(
        t.map_range(blend_noise.outputs[0], 0.4, 0.6), c1.outputs[0], c2.outputs[0]
    )

    # Thatch: last year's grass lying flat, streaky and greyer than the standing straw.
    streak_map = t.n(
        "ShaderNodeMapping",
        {"Vector": xy, "Scale": (14.0, 3.0, 1.0), "Rotation": (0, 0, 0.4)},
    )
    streak = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": streak_map.outputs[0],
            "Scale": 1.0,
            "Detail": 8.0,
            "Roughness": 0.7,
        },
    )
    thatch = t.mix(
        t.map_range(streak.outputs[0], 0.35, 0.7),
        palette.THATCH,
        palette.BLADE_STRAW,
    )
    patch = t.n("ShaderNodeTexNoise", {"Vector": xy, "Scale": 0.9, "Detail": 4.0})
    # Litter covers most of the floor; bare soil shows only in small patches.
    near_ground = t.mix(t.map_range(patch.outputs[0], 0.36, 0.46), soil_col, thatch)

    # Far grass colour (the real-time engine's palette): broad drifts of straw, bronze, sage.
    def nz(scale, off=0.0, detail=4.0):
        m = t.n("ShaderNodeMapping", {"Vector": xy, "Location": (off, -off * 0.7, 0)})
        return t.n(
            "ShaderNodeTexNoise",
            {"Vector": m.outputs[0], "Scale": scale, "Detail": detail},
        ).outputs[0]

    # On the real place the imagery carries the broad variation (albedo.py): the procedural
    # drifts stay only as a faint undertone, or they would lay fake blobs over the real ones.
    broad_k = 0.3 if maps else 1.0
    patch_a = nz(0.0045, 40)
    fine = nz(0.022, 11)
    drift = nz(0.007, 21)
    broad = nz(0.0022, -5)
    col = (
        t.mix(
            t.map_range(
                t.math(
                    "ADD",
                    patch_a,
                    t.math("MULTIPLY", t.math("SUBTRACT", fine, 0.5), 0.35),
                ),
                0.4,
                0.6,
            ),
            palette.GOLD,
            palette.STRAW,
        )
        if not maps
        else t.mix(0.5, palette.GOLD, palette.STRAW)
    )
    col = t.mix(
        t.math(
            "MULTIPLY",
            t.map_range(t.math("SUBTRACT", 1.0, patch_a), 0.5, 0.66),
            0.35 * broad_k,
        ),
        col,
        palette.OCHRE,
    )
    # Ochre and bronze are under half the straw's brightness: kept to a third, they tint the
    # hill; at 0.5 to 0.7 they made dark brown blobs 100 m across from the air.
    # Draws a little greener, never muddy: at 0.75 the olive read as brown smears from the air.
    col = t.mix(
        t.math(
            "MULTIPLY", t.map_range(attr_wet.outputs["Fac"], 0.3, 1.0), 0.35 * broad_k
        ),
        col,
        palette.OLIVE,
    )
    col = t.mix(
        t.math("MULTIPLY", t.map_range(drift, 0.5, 0.6), 0.45 * broad_k),
        col,
        palette.PALE,
    )
    col = t.mix(
        t.math(
            "MULTIPLY",
            t.map_range(t.math("SUBTRACT", 1.0, drift), 0.5, 0.64),
            0.3 * broad_k,
        ),
        col,
        palette.BRONZE,
    )
    col = t.mix(
        t.math("MULTIPLY", t.map_range(broad, 0.52, 0.62), 0.4 * broad_k),
        col,
        palette.SAGE,
    )
    # Dry grass seen from afar reads darker and richer than its blades: the canopy shades itself.
    far_grass = t.mix(1.0, col, (0.62, 0.55, 0.46, 1.0), blend="MULTIPLY")
    far_grass = t.n(
        "ShaderNodeHueSaturation", {"Color": far_grass, "Saturation": 1.18}
    ).outputs[0]
    # Tuft grain: bright crowns, dark gaps between them, combed by the wind into streaks; it is
    # what the eye reads as "grass" from 50 to 500 m, where single blades are under a pixel.
    comb = t.n(
        "ShaderNodeMapping",
        {"Vector": xy, "Scale": (1.0, 2.2, 1.0), "Rotation": (0, 0, -0.38)},
    )
    tuft = t.n(
        "ShaderNodeTexVoronoi",
        {"Vector": comb.outputs[0], "Scale": 5.0, "Randomness": 1.0},
        feature="F1",
    )
    grain = t.map_range(tuft.outputs["Distance"], 0.05, 0.55, 1.12, 0.55)
    tuft2 = t.n(
        "ShaderNodeTexVoronoi", {"Vector": comb.outputs[0], "Scale": 1.3}, feature="F1"
    )
    grain = t.math(
        "MULTIPLY", grain, t.map_range(tuft2.outputs["Distance"], 0.1, 0.6, 1.08, 0.78)
    )
    gcol = t.n(
        "ShaderNodeCombineColor", {"Red": grain, "Green": grain, "Blue": grain}
    ).outputs[0]
    far_grass = t.mix(1.0, far_grass, gcol, blend="MULTIPLY")

    dist = cam.outputs["View Distance"]
    # From 40 to 150 m up: density, mottling, clumps, soil and the trampled rows.
    aerial = t.math(
        "MULTIPLY",
        t.map_range(dist, 20.0, 60.0, interp="SMOOTHSTEP"),
        t.map_range(dist, 600.0, 1500.0, 1.0, 0.0),
    )
    # The real place's colour, from 15 m out (the close ground keeps the film's own look).
    real = t.map_range(dist, 15.0, 60.0, interp="SMOOTHSTEP")
    far_grass = albedo.apply(t, far_grass, xy, real, maps)
    far_grass = fielddetail.apply(t, far_grass, xy, aerial, walk, 0.3 if maps else 1.0)
    farness = t.map_range(dist, 8.0, 45.0, interp="SMOOTHSTEP")
    color = t.mix(farness, near_ground, far_grass)
    t.link(color, bsdf.inputs["Base Color"])

    # Dry soil and straw are matte: the scanned roughness alone read as wet mud into the sun.
    rough_mix = t.mix(
        farness,
        t.map_range(r1.outputs[0], 0.0, 1.0, 0.82, 1.0),
        0.95,
        data_type="FLOAT",
    )
    t.link(rough_mix, bsdf.inputs["Roughness"])
    bsdf.inputs["Specular IOR Level"].default_value = 0.18
    # Far grass is a velvet of thin stems: sheen gives the bright rim toward a low sun.
    t.link(t.map_range(dist, 20.0, 150.0, 0.0, 0.45), bsdf.inputs["Sheen Weight"])
    bsdf.inputs["Sheen Roughness"].default_value = 0.45
    bsdf.inputs["Sheen Tint"].default_value = palette.STRAW

    # Normals: soil normal map near, clods and tussock bumps everywhere.
    # The soil's cracks only where soil shows; under the thatch they read as cracked mud.
    soil_amt = t.map_range(patch.outputs[0], 0.46, 0.36, 0.0, 0.8)
    nmap = t.n("ShaderNodeNormalMap", {"Color": n1.outputs[0], "Strength": soil_amt})
    clods = t.n("ShaderNodeTexNoise", {"Vector": xy, "Scale": 3.5, "Detail": 6.0})
    tussock = t.n(
        "ShaderNodeTexVoronoi", {"Vector": xy, "Scale": 0.9}, feature="SMOOTH_F1"
    )
    bump_h = t.math(
        "ADD", clods.outputs[0], t.math("MULTIPLY", tussock.outputs["Distance"], 0.8)
    )
    bump_h = t.math(
        "SUBTRACT",
        bump_h,
        t.math("MULTIPLY", tuft.outputs["Distance"], t.math("MULTIPLY", farness, 0.6)),
    )
    bump = t.n(
        "ShaderNodeBump",
        {
            "Height": bump_h,
            # Sub-pixel bumps far away only darken the slopes facing away from the low sun
            # (brown smears from the air): fade them with distance.
            "Strength": t.map_range(dist, 30.0, 150.0, 0.35, 0.08),
            "Distance": 0.08,
            "Normal": nmap.outputs[0],
        },
    )
    t.link(bump.outputs[0], bsdf.inputs["Normal"])
    return mat


def build(
    world: World,
    samples: list[dict],
    assets: Path,
    col: bpy.types.Collection,
    walk: fielddetail.WalkMap | None = None,
    maps: dict | None = None,
) -> bpy.types.Object:
    ob = build_mesh(world, samples)
    col.objects.link(ob)
    ob.data.materials.append(material(assets, walk, maps))
    return ob
