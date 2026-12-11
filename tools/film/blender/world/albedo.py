"""The real place's colour from the air: NAIP imagery as a variation map over the film's grass.

tools/film/site/prepare.py resamples the 2018 NAIP imagery onto the film frame, divides out its
midday terrain shading and fills the tree crowns (the film grows its own oaks, lit by its own
sun). Here each pixel becomes a ratio to the imagery's own grass colour, and the shaders' grass is
multiplied by it. So the grass keeps the film's AgX golden-hour palette and the close-ups keep
today's look, while from the air the hill inherits the real patchiness: cattle trails and fire
roads, bare and dry patches, the grey brush, the drainages.

Over it, cattle terracettes: the thin contour trails stock wear into every steep California
grass hill, the strongest cue that a hill is real. They follow the 1 m lidar's contours (a 16-bit
height map), one every TERRACE_DH of rise, so 1-3 m apart on 15-50 % slopes, wander and branch on
noise, and break; each is a pale tread with a darker riser above it. prepare.py's mask says where
they run (slopes, off the swath and away from the oaks).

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
# From the cured orange toward pale straw and buff (luminance about kept); the swales' grey-green
# is baked into the textures by prepare.py.
TINT = (0.97, 1.02, 1.13)
# Terracettes: rise between trails (m), tread width (m), strength, tread and riser colour.
TERRACE_DH = 0.5
TERRACE_W = 0.4
TERRACE_K = 0.55
TREAD = (1.45, 1.33, 1.15)
RISER = (0.62, 0.62, 0.68)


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
    tr = albedo.get("terrace")
    if tr:
        out["terrace"] = {
            "z": image(assets / tr["z"], non_color=True),
            "mask": image(assets / tr["mask"], non_color=True),
            "half": float(tr["half"]),
            "zMin": float(tr["zMin"]),
            "zRange": float(tr["zRange"]),
            "maxSlope": float(tr["maxSlope"]),
        }
    return out


def _sample(t: Tree, xy, img: bpy.types.Image, half: float, interp: str = "Cubic"):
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
        interpolation=interp,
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
    toned = t.vmath("MULTIPLY", toned, TINT)
    lo = t.vmath("MAXIMUM", toned, (RATIO_MIN,) * 3)
    return t.vmath("MINIMUM", lo, (RATIO_MAX,) * 3)


def _noise(t: Tree, xy, scale: float, w: float = 0.0):
    return t.n(
        "ShaderNodeTexNoise",
        {"Vector": xy, "Scale": scale, "Detail": 2.0, "W": w},
        noise_dimensions="4D",
    ).outputs["Fac"]


def _band(t: Tree, phase, hw):
    """Tread (|g| < hw) and riser (just above it) profiles of one trail set, g = fract - 0.5."""
    g = t.math("SUBTRACT", t.math("FRACT", phase), 0.5)
    ag = t.math("ABSOLUTE", g)
    tread = t.map_range(ag, t.math("MULTIPLY", hw, 0.5), hw, 1.0, 0.0, "SMOOTHSTEP")
    up = t.map_range(g, hw, t.math("ADD", hw, 0.06), 0.0, 1.0, "SMOOTHSTEP")
    top = t.map_range(g, t.math("ADD", hw, 0.2), t.math("ADD", hw, 0.4), 1.0, 0.0)
    return tread, t.math("MULTIPLY", up, top)


def terraces(t: Tree, xy, maps: dict):
    """The colour factor of the cattle terracettes at this point (1 off them)."""
    tr = maps["terrace"]
    zs = t.n(
        "ShaderNodeSeparateColor",
        {"Color": _sample(t, xy, tr["z"], tr["half"], "Linear")},
    ).outputs[0]
    m = t.n(
        "ShaderNodeSeparateColor",
        {"Color": _sample(t, xy, tr["mask"], tr["half"], "Linear")},
    ).outputs
    z = t.math("MULTIPLY_ADD", zs, tr["zRange"], tr["zMin"])
    slope = t.math("MULTIPLY", m[1], tr["maxSlope"])
    # Tread half-width in phase units: W / spacing / 2, spacing = DH / slope.
    hw = t.math(
        "MINIMUM",
        t.math("MAXIMUM", t.math("MULTIPLY", slope, TERRACE_W / TERRACE_DH / 2), 0.05),
        0.3,
    )
    # The contours, wandered (broad and fine) so the trails drift across them and merge.
    # The rise between trails varies 0.7-1.3x over tens of metres, so the spacing is uneven.
    rise = t.map_range(
        _noise(t, xy, 0.012, 19.0), 0.3, 0.7, 0.7 * TERRACE_DH, 1.3 * TERRACE_DH
    )
    phase = t.math("DIVIDE", z, rise)
    for scale, amp, w in ((0.025, 2.0, 0.0), (0.15, 0.25, 3.0)):
        phase = t.math(
            "MULTIPLY_ADD", t.math("SUBTRACT", _noise(t, xy, scale, w), 0.5), amp, phase
        )
    tread1, riser1 = _band(t, phase, hw)
    keep1 = t.map_range(_noise(t, xy, 0.14, 7.0), 0.34, 0.44, 0.0, 1.0)
    # A sparser second set half a step off, on its own wander: the branches and cross-trails.
    phase2 = t.math(
        "MULTIPLY_ADD",
        t.math("SUBTRACT", _noise(t, xy, 0.04, 11.0), 0.5),
        1.5,
        t.math("ADD", phase, 0.5),
    )
    tread2, _ = _band(t, phase2, hw)
    keep2 = t.map_range(_noise(t, xy, 0.09, 13.0), 0.55, 0.62, 0.0, 1.0)
    tread = t.math(
        "MAXIMUM", t.math("MULTIPLY", tread1, keep1), t.math("MULTIPLY", tread2, keep2)
    )
    riser = t.math("MULTIPLY", riser1, keep1)
    # Faded out before the maps' edge (they extend their last row beyond it).
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": xy})
    edge = t.math(
        "MAXIMUM",
        t.math("ABSOLUTE", sep.outputs[0]),
        t.math("ABSOLUTE", sep.outputs[1]),
    )
    inside = t.map_range(edge, tr["half"] - 60.0, tr["half"] - 5.0, 1.0, 0.0)
    # Strength fades in and out over tens of metres: worn paths beside faint ones.
    fade = t.map_range(_noise(t, xy, 0.02, 17.0), 0.35, 0.65, 0.15, 1.0)
    k = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", m[0], TERRACE_K),
        t.math("MULTIPLY", inside, fade),
    )
    pale = t.mix(
        t.math("MULTIPLY", tread, k), (1.0, 1.0, 1.0), TREAD, data_type="VECTOR"
    )
    dark = t.mix(
        t.math("MULTIPLY", riser, k), (1.0, 1.0, 1.0), RISER, data_type="VECTOR"
    )
    return t.vmath("MULTIPLY", pale, dark)


def apply(t: Tree, col, xy, weight, maps: dict | None):
    """`col` times the imagery's ratio and the terracettes, by `weight` (0 near the camera, 1
    from the air)."""
    if maps is None:
        return col
    r = ratio(t, xy, maps)
    if "terrace" in maps:
        r = t.vmath("MULTIPLY", r, terraces(t, xy, maps))
    k = t.mix(weight, (1.0, 1.0, 1.0), r, data_type="VECTOR")
    return t.mix(1.0, col, k, blend="MULTIPLY")
