"""Field detail for the aerials (40 to 150 m up), shared by the terrain and grass shaders.

From the overview's height single tufts are under a pixel and the far-grass colour noise is 45 m
and up, so between about 1 m and 40 m the field read as one flat orange. This adds, in shader
nodes only (no geometry, so render memory and time stay where they were):

- grass density: thin patches, 3 to 11 m across, where the soil darkens through the stems;
- colour mottling: paler and more bronze drifts at the same scales;
- tuft clumps: 0.7 and 1.8 m crowns with dark gaps, each clump its own shade;
- soil: a few small bare patches;
- the robot's trampled rows (trample.py's map), laid over from the frame it walks them, lighter
  one way and darker the other like mown stripes.

Everything here fades in with view distance (`far`), so the chase's close ground is unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

import bpy
import numpy as np

from . import palette, trample
from .data import Timeline, World
from .nodes import Tree


@dataclass
class WalkMap:
    image: bpy.types.Image
    extent: tuple[float, float, float, float]
    frames: list[int]


def walk_map(world: World, tl: Timeline) -> WalkMap | None:
    """Bake trample.py's map into a packed float image, or None without rows or a timeline."""
    frames = [f["frame"] for f in tl.frames if f.get("robot")]
    roots = np.array([f["robot"][:2] for f in tl.frames if f.get("robot")])
    if not world.row_paths or not world.swath or not len(roots):
        return None
    data, extent = trample.walk_map(world.row_paths, frames, roots, world.swath)
    ny, nx, _ = data.shape
    img = bpy.data.images.new(
        "walk_map", nx, ny, alpha=True, float_buffer=True, is_data=True
    )
    img.colorspace_settings.name = "Non-Color"
    img.pixels.foreach_set(data.ravel())
    img.pack()
    walked = float(np.mean(data[..., 1] > 0.5))
    print(f"[field] walk map {nx}x{ny}, {walked:.0%} of it on a row band")
    return WalkMap(img, extent, [f["frame"] for f in tl.frames])


def frame_value(t: Tree, frames: list[int]):
    """A Value node that holds the scene frame (keyed every frame: no driver to trust)."""
    node = t.n("ShaderNodeValue")
    node.label = "scene frame"
    sock = node.outputs[0]
    for f in frames:
        sock.default_value = float(f)
        sock.keyframe_insert("default_value", frame=f)
    fcurves = t.tree.animation_data.action.fcurves
    for fc in fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
    return sock


def _noise(t: Tree, xy, scale: float, off: float, detail: float = 3.0):
    m = t.n("ShaderNodeMapping", {"Vector": xy, "Location": (off, off * 0.61, 0)})
    return t.n(
        "ShaderNodeTexNoise",
        {"Vector": m.outputs[0], "Scale": scale, "Detail": detail, "Roughness": 0.55},
    ).outputs[0]


def apply(t: Tree, col, xy, far, walk: WalkMap | None, synthetic: float = 1.0):
    """`col` with the field detail mixed in by `far` (0 near, 1 aerial); returns the new colour.

    `synthetic` scales the made-up patchiness (thin patches, mottling, bare soil): on the real
    place the imagery carries it (albedo.py), and both at once read as polka dots."""
    # Density: thin where two scales of noise agree, the soil darkening through the stems.
    dens = t.math(
        "ADD",
        _noise(t, xy, 0.09, 13.0),
        t.math("MULTIPLY", t.math("SUBTRACT", _noise(t, xy, 0.33, 71.0), 0.5), 0.6),
    )
    thin = t.math(
        "MULTIPLY", t.map_range(dens, 0.47, 0.64), t.math("MULTIPLY", far, synthetic)
    )
    out = t.mix(
        t.math("MULTIPLY", thin, 0.55), col, (0.74, 0.66, 0.58, 1.0), blend="MULTIPLY"
    )
    # Colour mottling: paler drifts and bronze ones, a few metres across.
    hue = _noise(t, xy, 0.2, -29.0)
    out = t.mix(
        t.math(
            "MULTIPLY",
            t.map_range(hue, 0.56, 0.72),
            t.math("MULTIPLY", far, 0.2 * synthetic),
        ),
        out,
        palette.PALE,
    )
    out = t.mix(
        t.math(
            "MULTIPLY",
            t.map_range(hue, 0.44, 0.3),
            t.math("MULTIPLY", far, 0.28 * synthetic),
        ),
        out,
        palette.BRONZE,
    )
    # Laid-over grass (the trampled rows) keeps the mottling but loses the clumps' gaps.
    unclumped = out
    # Tuft clumps: bright crowns, dark gaps, each clump a little lighter or darker than the next.
    clump = t.n(
        "ShaderNodeTexVoronoi",
        {"Vector": xy, "Scale": 0.55, "Randomness": 0.9},
        feature="F1",
    )
    clump2 = t.n(
        "ShaderNodeTexVoronoi",
        {"Vector": xy, "Scale": 1.45, "Randomness": 1.0},
        feature="F1",
    )
    shade = t.math(
        "MULTIPLY",
        t.map_range(clump.outputs["Distance"], 0.12, 0.55, 1.1, 0.8),
        t.map_range(clump2.outputs["Distance"], 0.1, 0.5, 1.06, 0.88),
    )
    tone = t.n("ShaderNodeSeparateColor", {"Color": clump.outputs["Color"]}).outputs[0]
    shade = t.math("MULTIPLY", shade, t.map_range(tone, 0.0, 1.0, 0.9, 1.1))
    shade = t.mix(far, 1.0, shade, data_type="FLOAT")
    shade_c = t.n(
        "ShaderNodeCombineColor", {"Red": shade, "Green": shade, "Blue": shade}
    ).outputs[0]
    out = t.mix(1.0, out, shade_c, blend="MULTIPLY")
    # Soil: a few small bare patches with ragged edges.
    bare = t.math(
        "ADD",
        _noise(t, xy, 0.055, 5.0, 4.0),
        t.math("MULTIPLY", t.math("SUBTRACT", _noise(t, xy, 0.8, 43.0), 0.5), 0.18),
    )
    soil = t.math(
        "MULTIPLY", t.map_range(bare, 0.72, 0.78), t.math("MULTIPLY", far, synthetic)
    )
    out = t.mix(t.math("MULTIPLY", soil, 0.45), out, (0.16, 0.11, 0.065, 1.0))

    if walk is None:
        return out
    # Trampled rows, from the frame the robot walks them (grown in over 8 frames).
    x0, y0, w, h = walk.extent
    uv = t.n(
        "ShaderNodeMapping",
        {"Vector": xy, "Location": (-x0 / w, -y0 / h, 0), "Scale": (1 / w, 1 / h, 1)},
        vector_type="POINT",
    )
    # Mapping applies scale before location: (xy * s) + loc.
    tex = t.n(
        "ShaderNodeTexImage",
        {"Vector": uv.outputs[0]},
        image=walk.image,
        interpolation="Linear",
        extension="EXTEND",
    )
    rgb = t.n("ShaderNodeSeparateColor", {"Color": tex.outputs["Color"]})
    frame = frame_value(t, walk.frames)
    grown = t.map_range(t.math("SUBTRACT", frame, rgb.outputs[0]), 0.0, 8.0)
    amount = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", grown, rgb.outputs[1]),
        t.math("MULTIPLY", far, 0.85),
    )
    # The clumps average about 0.93; lighter one way, darker the other, like mown stripes.
    stripe = t.mix(rgb.outputs[2], (0.78, 0.76, 0.73, 1.0), (1.09, 1.07, 1.01, 1.0))
    laid = t.mix(1.0, unclumped, stripe, blend="MULTIPLY")
    return t.mix(amount, out, laid)
