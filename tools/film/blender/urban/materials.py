"""Materials for the urban still: scanned CC0 surfaces (concrete, asphalt, soil) plus plain ones.

Every scanned surface is laid in world metres (the texture's real size from Poly Haven), shifted
per object so no two slabs repeat, and broken up by procedural dirt so the tiling never reads.
"""

from __future__ import annotations

from pathlib import Path

from world.nodes import Tree, image, new_material
from world.palette import srgb

# Real sizes of the scans (Poly Haven `dimensions`, metres).
SIZE = {"brushed_concrete_03": 2.0, "asphalt_02": 3.0, "leafy_grass": 2.0}


def _coords(t: Tree, size: float, rot_deg: float = 0.0):
    """World-metre texture coordinates, scaled to the scan, offset per object (Object Info random)."""
    tc = t.n("ShaderNodeTexCoord")
    rnd = t.n("ShaderNodeObjectInfo").outputs["Random"]
    off = t.n(
        "ShaderNodeCombineXYZ",
        {"X": t.math("MULTIPLY", rnd, 7.31), "Y": t.math("MULTIPLY", rnd, 3.17)},
    )
    world = t.n(
        "ShaderNodeVectorTransform",
        {"Vector": tc.outputs["Object"]},
        vector_type="POINT",
        convert_from="OBJECT",
        convert_to="WORLD",
    )
    p = t.vmath("ADD", world.outputs[0], off.outputs[0])
    m = t.n(
        "ShaderNodeMapping",
        {
            "Vector": p,
            "Scale": (1 / size, 1 / size, 1 / size),
            "Rotation": (0, 0, rot_deg * 3.14159 / 180),
        },
    )
    return m.outputs[0], world.outputs[0]


def _scan(t: Tree, assets: Path, key: str, vec):
    root = assets / key
    diff = t.n(
        "ShaderNodeTexImage", {"Vector": vec}, image=image(root / f"{key}_diff_2k.jpg")
    )
    nor = t.n(
        "ShaderNodeTexImage",
        {"Vector": vec},
        image=image(root / f"{key}_nor_gl_2k.jpg", True),
    )
    rough = t.n(
        "ShaderNodeTexImage",
        {"Vector": vec},
        image=image(root / f"{key}_rough_2k.jpg", True),
    )
    return diff.outputs[0], nor.outputs[0], rough.outputs[0]


def _grime(t: Tree, world, scale: float, lo: float, hi: float):
    """Large soft blotches (0..1) for dirt, wear and damp."""
    n = t.n(
        "ShaderNodeTexNoise",
        {"Vector": world, "Scale": scale, "Detail": 6.0, "Roughness": 0.6},
    )
    return t.map_range(n.outputs[0], lo, hi, interp="SMOOTHSTEP")


def concrete(
    assets: Path,
    name: str = "urban_concrete",
    tint=(1.0, 1.0, 1.0),
    edge_dirt: bool = True,
):
    """Broom-finished sidewalk concrete: pale, dusty, darker and dirtier toward the joints."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    vec, world = _coords(t, SIZE["brushed_concrete_03"], rot_deg=90)
    diff, nor, rough = _scan(t, assets, "brushed_concrete_03", vec)
    # The scan is a warm grey-brown; California sidewalks read paler and cooler.
    col = t.n(
        "ShaderNodeHueSaturation", {"Color": diff, "Saturation": 0.55, "Value": 1.45}
    ).outputs[0]
    col = t.mix(1.0, col, (*tint, 1.0), blend="MULTIPLY")
    blot = _grime(t, world, 0.9, 0.45, 0.8)
    col = t.mix(t.math("MULTIPLY", blot, 0.35), col, srgb("#8d8576"), blend="MULTIPLY")
    if edge_dirt:
        # Generated coordinates run 0..1 over each slab's box: dirt collects within ~6 cm of a joint.
        gen = t.n("ShaderNodeTexCoord").outputs["Generated"]
        sep = t.n("ShaderNodeSeparateXYZ", {"Vector": gen})
        ex = t.math("MINIMUM", sep.outputs[0], t.math("SUBTRACT", 1.0, sep.outputs[0]))
        ey = t.math("MINIMUM", sep.outputs[1], t.math("SUBTRACT", 1.0, sep.outputs[1]))
        ex = t.math("MULTIPLY", ex, 1.5)  # slab length 1.5 m: generated x to metres
        ey = t.math("MULTIPLY", ey, 1.8)
        edge = t.map_range(
            t.math("MINIMUM", ex, ey), 0.0, 0.1, 1.0, 0.0, interp="SMOOTHSTEP"
        )
        speck = t.n(
            "ShaderNodeTexNoise", {"Vector": world, "Scale": 40.0, "Detail": 2.0}
        ).outputs[0]
        edge = t.math("MULTIPLY", edge, t.map_range(speck, 0.3, 0.7, 0.4, 1.0))
        col = t.mix(t.math("MULTIPLY", edge, 0.85), col, srgb("#4f473b"))
        # Soil and dust washed onto the slabs from the verge (its edge at world y = VERGE[0]).
        wy = t.n("ShaderNodeSeparateXYZ", {"Vector": world}).outputs[1]
        spill = t.map_range(wy, 0.6 - 0.16, 0.6, 0.0, 1.0, interp="SMOOTHSTEP")
        spill = t.math("MULTIPLY", spill, t.map_range(speck, 0.25, 0.65, 0.3, 1.0))
        col = t.mix(t.math("MULTIPLY", spill, 0.65), col, srgb("#7c6a4f"))
    # Every slab poured on its own day: its own shade.
    rnd = t.n("ShaderNodeObjectInfo").outputs["Random"]
    col = t.n(
        "ShaderNodeHueSaturation",
        {"Color": col, "Value": t.map_range(rnd, 0, 1, 0.8, 1.12)},
    ).outputs[0]
    r = t.map_range(rough, 0.0, 1.0, 0.72, 0.95)
    if edge_dirt:
        # Sprinkler overspray: the slabs nearest the verge damp in blotches, darker and less rough.
        damp = t.map_range(wy, 0.6 - 0.55, 0.6 - 0.05, 0.0, 1.0, interp="SMOOTHSTEP")
        damp = t.math("MULTIPLY", damp, _grime(t, world, 2.2, 0.42, 0.62))
        col = t.mix(
            t.math("MULTIPLY", damp, 0.55), col, srgb("#6b655b"), blend="MULTIPLY"
        )
        r = t.mix(t.math("MULTIPLY", damp, 0.6), r, 0.35, data_type="FLOAT")
    nmap = t.n("ShaderNodeNormalMap", {"Color": nor, "Strength": 1.3})
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": r,
            "Normal": nmap.outputs[0],
            "Specular IOR Level": 0.35,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def asphalt(assets: Path, name: str = "urban_asphalt"):
    """Sun-faded asphalt with its scanned cracks, oil-darkened down the middle of each lane."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    vec, world = _coords(t, SIZE["asphalt_02"])
    diff, nor, rough = _scan(t, assets, "asphalt_02", vec)
    col = t.n(
        "ShaderNodeHueSaturation", {"Color": diff, "Saturation": 0.5, "Value": 1.05}
    ).outputs[0]
    blot = _grime(t, world, 0.35, 0.4, 0.75)
    col = t.mix(t.math("MULTIPLY", blot, 0.4), col, srgb("#3b3a38"), blend="MULTIPLY")
    r = t.map_range(rough, 0.0, 1.0, 0.68, 0.92)
    nmap = t.n("ShaderNodeNormalMap", {"Color": nor, "Strength": 1.0})
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": r,
            "Normal": nmap.outputs[0],
            "Specular IOR Level": 0.4,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def soil(assets: Path, name: str = "urban_soil"):
    """The verge: leafy soil, drier and paler in blotches (a city strip watered unevenly)."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    vec, world = _coords(t, SIZE["leafy_grass"])
    diff, nor, rough = _scan(t, assets, "leafy_grass", vec)
    dry = _grime(t, world, 0.6, 0.4, 0.7)
    col = t.n(
        "ShaderNodeHueSaturation", {"Color": diff, "Saturation": 0.85, "Value": 0.95}
    ).outputs[0]
    col = t.mix(t.math("MULTIPLY", dry, 0.55), col, srgb("#9c8463"), blend="MULTIPLY")
    nmap = t.n("ShaderNodeNormalMap", {"Color": nor, "Strength": 1.2})
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": t.map_range(rough, 0, 1, 0.8, 1.0),
            "Normal": nmap.outputs[0],
            "Specular IOR Level": 0.3,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def plain(
    name: str,
    color,
    rough: float = 0.5,
    metal: float = 0.0,
    spec: float = 0.5,
    coat: float = 0.0,
    noise: float = 0.0,
    transmission: float = 0.0,
    alpha: float = 1.0,
):
    """A plain principled material; `noise` darkens it in soft blotches (wear, dust)."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    col = color if len(color) == 4 else (*color, 1.0)
    if noise:
        tc = t.n("ShaderNodeTexCoord").outputs["Object"]
        n = t.n(
            "ShaderNodeTexNoise", {"Vector": tc, "Scale": 6.0, "Detail": 5.0}
        ).outputs[0]
        col = t.mix(
            t.map_range(n, 0.35, 0.75, 0.0, noise),
            col,
            (0.25, 0.23, 0.2, 1.0),
            blend="MULTIPLY",
        )
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": rough,
            "Metallic": metal,
            "Specular IOR Level": spec,
            "Coat Weight": coat,
            "Transmission Weight": transmission,
            "Alpha": alpha,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def paint_line(name: str = "urban_paint_line"):
    """Worn white road paint: asphalt shows through where tyres have scrubbed it."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    tc = t.n("ShaderNodeTexCoord").outputs["Object"]
    n = t.n(
        "ShaderNodeTexNoise",
        {"Vector": tc, "Scale": 9.0, "Detail": 8.0, "Roughness": 0.7},
    ).outputs[0]
    worn = t.map_range(n, 0.42, 0.58, 0.0, 1.0)
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {"Base Color": srgb("#d8d6cc"), "Roughness": 0.6, "Alpha": worn},
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    mat.blend_method = "HASHED"
    return mat


def leaf_litter(name: str = "urban_leaf_dry"):
    """Fallen plane-tree leaves, two-sided: a darker, glossier top and a paler, felted underside;
    each leaf its own colour from late-green through yellow and tan to russet and old brown, with
    darker veins and browned margins."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    rnd = t.n("ShaderNodeObjectInfo").outputs["Random"]
    ramp = t.n("ShaderNodeValToRGB", {"Fac": rnd})
    cr = ramp.color_ramp
    cr.elements[0].color = srgb("#7d7a3a")  # late green
    cr.elements[1].color = srgb("#4f3420")  # old brown
    for pos, hexc in (
        (0.15, "#a08a3c"),
        (0.3, "#b39556"),
        (0.5, "#93703f"),
        (0.68, "#7a4f2a"),
        (0.84, "#6a4a2c"),
    ):
        e = cr.elements.new(pos)
        e.color = srgb(hexc)
    col = ramp.outputs[0]
    oc = t.n("ShaderNodeTexCoord").outputs["Object"]
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": oc})
    rad = t.math(
        "SQRT",
        t.math(
            "ADD",
            t.math("MULTIPLY", sep.outputs[0], sep.outputs[0]),
            t.math("MULTIPLY", sep.outputs[1], sep.outputs[1]),
        ),
    )
    # Five main veins radiating from the stalk, a little darker; margins browned and dry.
    ang = t.math("ARCTAN2", sep.outputs[1], sep.outputs[0])
    vein = t.map_range(
        t.math("ABSOLUTE", t.math("SINE", t.math("MULTIPLY", ang, 2.5))),
        0.0,
        0.08,
        1.0,
        0.0,
    )
    col = t.mix(t.math("MULTIPLY", vein, 0.35), col, srgb("#3f2a18"))
    col = t.mix(t.map_range(rad, 0.045, 0.075, 0.0, 0.6), col, srgb("#4a3019"))
    back = t.n("ShaderNodeNewGeometry").outputs["Backfacing"]
    under = t.n(
        "ShaderNodeHueSaturation", {"Color": col, "Saturation": 0.6, "Value": 1.35}
    ).outputs[0]
    col = t.mix(back, col, under)
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": t.map_range(back, 0, 1, 0.5, 0.85),
            "Specular IOR Level": 0.35,
        },
    )
    trans = t.n("ShaderNodeBsdfTranslucent", {"Color": col})
    mix = t.n("ShaderNodeMixShader", {"Fac": 0.22})
    t.link(bsdf.outputs[0], mix.inputs[1])
    t.link(trans.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return mat


def lawn_grass(name: str = "urban_grass"):
    """City verge grass in late summer: green where the sprinkler reaches, straw where it does not."""
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    along = t.n(
        "ShaderNodeAttribute", attribute_name="along", attribute_type="GEOMETRY"
    ).outputs["Fac"]
    inst = t.n("ShaderNodeObjectInfo").outputs["Random"]
    geo = t.n("ShaderNodeNewGeometry").outputs["Position"]
    patch = t.n(
        "ShaderNodeTexNoise", {"Vector": geo, "Scale": 0.7, "Detail": 3.0}
    ).outputs[0]
    pick = t.math(
        "FRACT",
        t.math("ADD", t.math("MULTIPLY", inst, 0.5), t.math("MULTIPLY", patch, 1.2)),
    )
    ramp = t.n("ShaderNodeValToRGB", {"Fac": pick})
    cr = ramp.color_ramp
    cr.elements[0].color = srgb("#5d6b34")
    cr.elements[1].color = srgb("#6f7a3c")
    for pos, hexc in (
        (0.3, "#7d8442"),
        (0.5, "#a59a5e"),
        (0.62, "#c4b07a"),
        (0.8, "#68773a"),
    ):
        e = cr.elements.new(pos)
        e.color = srgb(hexc)
    col = t.mix(
        t.map_range(along, 0.3, 0.0, 0.0, 0.6), ramp.outputs[0], srgb("#4a4428")
    )
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {"Base Color": col, "Roughness": 0.5, "Specular IOR Level": 0.4},
    )
    trans = t.n(
        "ShaderNodeBsdfTranslucent",
        {"Color": t.mix(1.0, col, (1.1, 1.15, 0.6, 1.0), blend="MULTIPLY")},
    )
    mix = t.n("ShaderNodeMixShader", {"Fac": 0.4})
    t.link(bsdf.outputs[0], mix.inputs[1])
    t.link(trans.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return mat
