"""Cycles materials for the Rangehand: warm-white paint, graphite, one orange accent, rubber.

Paint and graphite carry a faint noise in roughness and a micro bump, so large panels break
up the light like real finishes instead of reading as CG plastic.
"""

from __future__ import annotations

import bpy

# (base colour sRGB hex, roughness, metallic, coat weight, bump strength)
SPEC = {
    "paint": ("#e6e1d6", 0.42, 0.0, 0.25, 0.04),  # matte warm-white painted aluminium
    "paint_edge": ("#d9d3c6", 0.5, 0.0, 0.1, 0.05),  # inner panels, a shade deeper
    "graphite": ("#2a2d31", 0.48, 0.0, 0.15, 0.06),  # moulded graphite covers
    "anodised": ("#1e2125", 0.34, 0.85, 0.0, 0.02),  # dark anodised actuator housings
    "metal": ("#b9bcc0", 0.3, 1.0, 0.0, 0.0),  # machined aluminium output rings
    "rubber": ("#141415", 0.82, 0.0, 0.0, 0.12),  # feet and grip pads
    "accent": ("#e0662c", 0.4, 0.0, 0.2, 0.02),  # the single orange accent
    "glass": ("#040506", 0.04, 0.0, 1.0, 0.0),  # sensor windows
    "ink": ("#3a3d42", 0.55, 0.0, 0.0, 0.0),  # printed wordmark
}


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
    if name == "glass":
        bsdf.inputs["Coat Roughness"].default_value = 0.02
    return mat


def make_all() -> dict[str, bpy.types.Material]:
    """One material per finish, reused if the scene already has it."""
    out = {}
    for name in SPEC:
        out[name] = bpy.data.materials.get(f"RH_{name}") or _make(name)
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
