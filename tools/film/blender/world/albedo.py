"""The real place's colour from the air: NAIP imagery as a variation map over the film's grass.

tools/film/site/prepare.py resamples the 2018 NAIP imagery onto the film frame, divides out its
midday terrain shading and fills the tree crowns (the film grows its own oaks, lit by its own
sun). Here each pixel becomes a ratio to the imagery's own grass colour, and the shaders' grass is
multiplied by it. So the grass keeps the film's AgX golden-hour palette and the close-ups keep
today's look, while from the air the hill inherits the real patchiness: cattle trails and fire
roads, bare and dry patches, the grey brush, the drainages.

Two textures: near (+-1000 m at 0.5 m) and far (+-3000 m at 4 m), picked by position. The ratio
is clamped and its colour partly toned down to luminance, so a cast in the imagery never
outweighs the palette.
"""

from __future__ import annotations

from pathlib import Path

import bpy

from .nodes import Tree, image

# How much of the imagery's colour (vs its brightness alone) carries into the grass.
CHROMA = 0.8
# Brightness contrast over the imagery's: deshaded, resampled NAIP is flatter than the ground a
# drone sees at golden hour, where every trail and bare patch catches the raking light.
CONTRAST = 1.7
RATIO_MIN = 0.3
RATIO_MAX = 1.9


def load(albedo: dict | None, assets: Path) -> dict | None:
    """The two images (packed by scene.py with the rest), or None on the procedural hill."""
    if not albedo:
        return None
    out = {"grass": albedo["grassLinear"]}
    for key in ("near", "far"):
        a = albedo[key]
        img = image(assets / a["file"])
        img.colorspace_settings.name = "sRGB"
        out[key] = (img, float(a["half"]))
    return out


def _sample(t: Tree, xy, img: bpy.types.Image, half: float):
    # Film (x, y) to the image's 0..1 (the image is written north-up, rows from the south).
    uv = t.n(
        "ShaderNodeMapping",
        {"Vector": xy, "Location": (0.5, 0.5, 0), "Scale": (0.5 / half, 0.5 / half, 1)},
        vector_type="POINT",
    )
    return t.n(
        "ShaderNodeTexImage",
        {"Vector": uv.outputs[0]},
        image=img,
        interpolation="Cubic",
        extension="EXTEND",
    ).outputs["Color"]


def ratio(t: Tree, xy, maps: dict):
    """The imagery over its grass colour at this point (1 where it says plain grass)."""
    near_img, near_half = maps["near"]
    far_img, far_half = maps["far"]
    near = _sample(t, xy, near_img, near_half)
    far = _sample(t, xy, far_img, far_half)
    # The near texture inside its square, eased into the far one over its last 60 m.
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": xy})
    edge = t.math(
        "MAXIMUM",
        t.math("ABSOLUTE", sep.outputs[0]),
        t.math("ABSOLUTE", sep.outputs[1]),
    )
    inside = t.map_range(edge, near_half - 60.0, near_half - 5.0, 1.0, 0.0)
    col = t.mix(inside, far, near)
    g = maps["grass"]
    rgb = t.n(
        "ShaderNodeVectorMath",
        {"Vector": col, 1: (1 / g[0], 1 / g[1], 1 / g[2])},
        operation="MULTIPLY",
    ).outputs[0]
    lum = t.vmath("DOT_PRODUCT", rgb, (0.2126, 0.7152, 0.0722), out=1)
    grey = t.n("ShaderNodeCombineXYZ", {"X": lum, "Y": lum, "Z": lum}).outputs[0]
    toned = t.mix(CHROMA, grey, rgb, data_type="VECTOR")
    # Stretch the brightness about the grass's (lum 1): lum ** CONTRAST, hue kept.
    gain = t.math("POWER", t.math("MAXIMUM", lum, 0.05), CONTRAST - 1.0)
    toned = t.vmath("SCALE", toned, None)
    toned.node.inputs["Scale"].default_value = 1.0
    t.link(gain, toned.node.inputs["Scale"])
    lo = t.vmath("MAXIMUM", toned, (RATIO_MIN,) * 3)
    return t.vmath("MINIMUM", lo, (RATIO_MAX,) * 3)


def apply(t: Tree, col, xy, weight, maps: dict | None):
    """`col` times the imagery's ratio, by `weight` (0 near the camera, 1 from the air)."""
    if maps is None:
        return col
    r = ratio(t, xy, maps)
    k = t.mix(weight, (1.0, 1.0, 1.0), r, data_type="VECTOR")
    return t.mix(1.0, col, k, blend="MULTIPLY")
