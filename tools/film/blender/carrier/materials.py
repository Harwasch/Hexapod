"""The carrier's finishes: the hexapod's own (robot/materials.py) so both read as one maker's,
plus the few a vehicle needs that the robot has none of: tyre rubber, a red e-stop head and
red tail lamps (functional colours, kept tiny). No pink: that colour is the flags'.
"""

from __future__ import annotations

import bpy
from robot import materials as robot_materials


def _principled(name: str, rgb, rough: float, emit: float = 0.0) -> bpy.types.Material:
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1.0)
    b.inputs["Roughness"].default_value = rough
    if emit > 0:
        b.inputs["Emission Color"].default_value = (*rgb, 1.0)
        b.inputs["Emission Strength"].default_value = emit
    return mat


def _tyre() -> bpy.types.Material:
    """Tyre rubber: a touch lighter and rougher than the robot's pads, dust in the tread."""
    mat = bpy.data.materials.get("CR_tyre")
    if mat is not None:
        return mat
    mat = bpy.data.materials.new("CR_tyre")
    mat.use_nodes = True
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = 40.0
    tex.inputs["Detail"].default_value = 8.0
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs["A"].default_value = (0.022, 0.022, 0.024, 1.0)
    mix.inputs["B"].default_value = robot_materials.DUST
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.inputs["From Min"].default_value = 0.5
    ramp.inputs["From Max"].default_value = 0.8
    ramp.inputs["To Max"].default_value = 0.45
    nt.links.new(tex.outputs["Fac"], ramp.inputs["Value"])
    nt.links.new(ramp.outputs["Result"], mix.inputs["Factor"])
    nt.links.new(mix.outputs["Result"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.85
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    bump.inputs["Distance"].default_value = 0.001
    nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return mat


def make_all() -> dict[str, bpy.types.Material]:
    m = robot_materials.make_all()
    m["tyre"] = _tyre()
    m["estop"] = _principled("CR_estop", (0.55, 0.03, 0.02), 0.35)
    m["tail_lamp"] = _principled("CR_tail_lamp", (0.6, 0.02, 0.01), 0.2, emit=2.0)
    m["lamp_off"] = _principled("CR_lamp_off", (0.75, 0.75, 0.72), 0.08)
    return m
