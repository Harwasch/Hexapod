"""Cycles materials for the Rangehand: warm-white paint, graphite, one orange accent, rubber,
the solar top's cells under glass and the drone pad's printed target.

Paint and graphite carry a faint noise in roughness and a micro bump, so large panels break
up the light like real finishes instead of reading as CG plastic.
"""

from __future__ import annotations

import bpy

# (base colour sRGB hex, roughness, metallic, coat weight, bump strength)
SPEC = {
    "paint": ("#e4ddd0", 0.5, 0.0, 0.08, 0.03),  # matte bone, the faintest clear coat
    "paint_edge": ("#d6cfc1", 0.55, 0.0, 0.05, 0.04),  # inner panels, a shade deeper
    "graphite": ("#26292d", 0.42, 0.35, 0.0, 0.05),  # graphite, fine anodised grain
    "anodised": ("#1b1e22", 0.38, 0.7, 0.0, 0.03),  # dark anodised actuator housings
    "metal": ("#a9adb2", 0.32, 1.0, 0.0, 0.0),  # machined aluminium, used sparingly
    "rubber": ("#151516", 0.8, 0.0, 0.0, 0.12),  # feet and grip pads
    "accent": ("#d9622b", 0.42, 0.0, 0.1, 0.02),  # the single orange accent
    "glass": ("#040506", 0.04, 0.0, 1.0, 0.0),  # sensor windows
    "lidar": ("#12040a", 0.06, 0.0, 1.0, 0.0),  # IR-dark lidar window, a hint of plum
    # Solar top: mono cells and the backsheet between them, both under one glass clear coat.
    "solar_cell": ("#050a16", 0.5, 0.0, 0.3, 0.0),
    "solar_back": ("#272c35", 0.55, 0.0, 0.3, 0.0),
    # Busbars: printed silver paste seen through the glass, dull, so the cells stay dark.
    "solar_bar": ("#5d636b", 0.55, 0.6, 0.3, 0.0),
    # Drone pad: matte grey rubber, a printed black-and-white landing target.
    "pad": ("#3b3e42", 0.78, 0.0, 0.0, 0.1),
    "print_white": ("#e8e7e1", 0.62, 0.0, 0.0, 0.0),
    "print_black": ("#0d0e0f", 0.7, 0.0, 0.0, 0.0),
}
GLAZED = {"glass", "lidar", "solar_cell", "solar_back", "solar_bar"}  # glass-smooth clear coat


def _rgb(hex_: str) -> tuple[float, float, float, float]:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    h = hex_.lstrip("#")
    return (*(lin(int(h[i : i + 2], 16) / 255) for i in (0, 2, 4)), 1.0)


def _make(name: str) -> bpy.types.Material:
    col, rough, metal, coat, bump = SPEC[name]
    mat = bpy.data.materials.new(f"RH_{name}")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = _rgb(col)
    bsdf.inputs["Metallic"].default_value = metal
    bsdf.inputs["Coat Weight"].default_value = coat
    bsdf.inputs["Coat Roughness"].default_value = 0.25
    # Roughness varies a little across a panel; a fine bump for paint peel or bead blast.
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = 180.0
    tex.inputs["Detail"].default_value = 6.0
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.inputs["To Min"].default_value = rough * 0.88
    ramp.inputs["To Max"].default_value = min(1.0, rough * 1.12)
    nt.links.new(tex.outputs["Fac"], ramp.inputs["Value"])
    nt.links.new(ramp.outputs["Result"], bsdf.inputs["Roughness"])
    if bump > 0:
        bn = nt.nodes.new("ShaderNodeBump")
        bn.inputs["Strength"].default_value = bump
        bn.inputs["Distance"].default_value = 0.0004
        nt.links.new(tex.outputs["Fac"], bn.inputs["Height"])
        nt.links.new(bn.outputs["Normal"], bsdf.inputs["Normal"])
    if name in GLAZED:
        bsdf.inputs["Coat Roughness"].default_value = 0.02
        bsdf.inputs["Coat IOR"].default_value = 1.52
    if name.startswith("solar"):
        # Under anti-reflective glass: the cell's own sheen is faint, and a light, faintly
        # rough coat keeps a crisp highlight without the sky washing the field grey at grazing
        # angles.
        bsdf.inputs["Specular IOR Level"].default_value = 0.05
        bsdf.inputs["Coat Roughness"].default_value = 0.1
        bsdf.inputs["Coat IOR"].default_value = 1.33
    return mat


DUST = (0.36, 0.29, 0.2, 1.0)  # dry hillside soil, linear


def _dusty(name: str, x0: float, x1: float, amount: float) -> bpy.types.Material:
    """`name`'s finish with soil dust building toward the foot: along the part's own +x
    (the tibia's axis) from x0 to x1, broken up by noise."""
    mat = _make(name).copy()
    mat.name = f"RH_{name}_dusty"
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(coord.outputs["Object"], sep.inputs["Vector"])
    grad = nt.nodes.new("ShaderNodeMapRange")
    grad.inputs["From Min"].default_value = x0
    grad.inputs["From Max"].default_value = x1
    nt.links.new(sep.outputs["X"], grad.inputs["Value"])
    blot = nt.nodes.new("ShaderNodeTexNoise")
    blot.inputs["Scale"].default_value = 60.0
    blot.inputs["Detail"].default_value = 8.0
    nt.links.new(coord.outputs["Object"], blot.inputs["Vector"])
    edge = nt.nodes.new("ShaderNodeMapRange")
    edge.inputs["From Min"].default_value = 0.35
    edge.inputs["From Max"].default_value = 0.75
    nt.links.new(blot.outputs["Fac"], edge.inputs["Value"])
    fac = nt.nodes.new("ShaderNodeMath")
    fac.operation = "MULTIPLY"
    nt.links.new(grad.outputs["Result"], fac.inputs[0])
    nt.links.new(edge.outputs["Result"], fac.inputs[1])
    k = nt.nodes.new("ShaderNodeMath")
    k.operation = "MULTIPLY"
    k.inputs[1].default_value = amount
    nt.links.new(fac.outputs["Value"], k.inputs[0])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs["B"].default_value = DUST
    mix.inputs["A"].default_value = bsdf.inputs["Base Color"].default_value[:]
    nt.links.new(k.outputs["Value"], mix.inputs["Factor"])
    nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    rough = nt.nodes.new("ShaderNodeMix")
    rough.data_type = "FLOAT"
    rough.inputs["B"].default_value = 0.92
    src = bsdf.inputs["Roughness"].links[0].from_socket
    nt.links.new(src, rough.inputs["A"])
    nt.links.new(k.outputs["Value"], rough.inputs["Factor"])
    nt.links.new(rough.outputs["Result"], bsdf.inputs["Roughness"])
    return mat


def make_all() -> dict[str, bpy.types.Material]:
    """One material per finish, reused if the scene already has it."""
    out = {}
    for name in SPEC:
        out[name] = bpy.data.materials.get(f"RH_{name}") or _make(name)
    # Used, but clean: dust on the lower tibia, the ankle and the rubber feet.
    for name, x0, x1, amt in (("paint", 0.08, 0.2, 0.55), ("graphite", 0.1, 0.25, 0.75),
                              ("rubber", -0.05, 0.0, 0.7)):
        key = f"{name}_dusty"
        out[key] = bpy.data.materials.get(f"RH_{key}") or _dusty(name, x0, x1, amt)
    lamp = bpy.data.materials.get("RH_lamp")
    if lamp is None:
        lamp = bpy.data.materials.new("RH_lamp")
        lamp.use_nodes = True
        b = lamp.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (1.0, 0.95, 0.88, 1.0)
        b.inputs["Emission Color"].default_value = (1.0, 0.93, 0.82, 1.0)
        b.inputs["Emission Strength"].default_value = 6.0
    out["lamp"] = lamp
    return out
