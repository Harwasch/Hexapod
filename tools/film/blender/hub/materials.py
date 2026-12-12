"""The Hub's finishes: the robot's own (warm-white paint, graphite, one orange accent, rubber,
the drone pad's print) plus the few a field base needs that a robot does not.

The box is painted the robot's bone white, so a parked robot reads as part of the same kit;
the panels are the robot's solar cells under glass at module scale. Pink stays reserved for the
restoration flags and the map pins: the perimeter is white stakes with a grey rope.
"""

from __future__ import annotations

import bpy
from robot import materials as RM
from world import props
from world.palette import srgb


def _plain(name, col, rough, metal=0.0, coat=0.0, emit=None, strength=0.0):
    mat = bpy.data.materials.get(name)
    if mat:
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = srgb(col)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Coat Weight"].default_value = coat
    if emit is not None:
        b.inputs["Emission Color"].default_value = srgb(emit)
        b.inputs["Emission Strength"].default_value = strength
    return mat


def _panel() -> bpy.types.Material:
    """A 108 half-cut-cell module: 6 x 18 dark cells on a grey backsheet, under one glass coat
    (the robot's solar_cell/solar_back finishes as a brick pattern in the panel's UVs)."""
    mat = bpy.data.materials.get("HUB_panel")
    if mat:
        return mat
    mat = bpy.data.materials.new("HUB_panel")
    mat.use_nodes = True
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    uv = nt.nodes.new("ShaderNodeTexCoord")
    sc = nt.nodes.new("ShaderNodeMapping")
    sc.inputs["Scale"].default_value = (18.0, 6.0, 1.0)
    nt.links.new(uv.outputs["UV"], sc.inputs["Vector"])
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.offset = 0.0
    br.squash = 1.0
    br.inputs["Scale"].default_value = 1.0
    br.inputs["Brick Width"].default_value = 1.0
    br.inputs["Row Height"].default_value = 1.0
    br.inputs["Mortar Size"].default_value = 0.035
    br.inputs["Color1"].default_value = RM._rgb(RM.SPEC["solar_cell"][0])
    br.inputs["Color2"].default_value = RM._rgb(RM.SPEC["solar_cell"][0])
    br.inputs["Mortar"].default_value = RM._rgb("#3a3f47")
    nt.links.new(sc.outputs["Vector"], br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.5
    b.inputs["Specular IOR Level"].default_value = 0.05
    b.inputs["Coat Weight"].default_value = 0.3
    b.inputs["Coat Roughness"].default_value = 0.1
    b.inputs["Coat IOR"].default_value = 1.33
    return mat


def _checker_plate() -> bpy.types.Material:
    """The lane and bay floor: painted steel tread plate, worn to the metal where wheels run."""
    mat = bpy.data.materials.get("HUB_floor")
    if mat:
        return mat
    mat = bpy.data.materials.new("HUB_floor")
    mat.use_nodes = True
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = srgb("#4a4d51")
    b.inputs["Metallic"].default_value = 0.6
    b.inputs["Roughness"].default_value = 0.55
    co = nt.nodes.new("ShaderNodeTexCoord")
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 30.0
    wave.inputs["Distortion"].default_value = 0.0
    nt.links.new(co.outputs["Object"], wave.inputs["Vector"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    bump.inputs["Distance"].default_value = 0.002
    nt.links.new(wave.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return mat


def _weathered(base: bpy.types.Material) -> bpy.types.Material:
    """The bone paint after a season on a ranch: soil dust splashed up the lower walls, settled on
    the roof, and faint streaks run down from the top rail. By world height (the box stands on
    level ground at z 0) and the surface normal, broken up by noise."""
    mat = bpy.data.materials.get("HUB_box_weathered")
    if mat:
        return mat
    mat = base.copy()
    mat.name = "HUB_box_weathered"
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs["Vector"])
    low = nt.nodes.new("ShaderNodeMapRange")  # 1 at the ground, 0 by 0.9 m
    low.inputs["From Min"].default_value = 0.9
    low.inputs["From Max"].default_value = 0.15
    nt.links.new(sep.outputs["Z"], low.inputs["Value"])
    nrm = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], nrm.inputs["Vector"])
    up = nt.nodes.new("ShaderNodeMapRange")  # upward faces hold dust
    up.inputs["From Min"].default_value = 0.8
    up.inputs["From Max"].default_value = 1.0
    up.inputs["To Max"].default_value = 0.55
    nt.links.new(nrm.outputs["Z"], up.inputs["Value"])
    streak = nt.nodes.new("ShaderNodeTexNoise")  # long vertical streaks
    streak.inputs["Scale"].default_value = 6.0
    streak.inputs["Detail"].default_value = 3.0
    sc = nt.nodes.new("ShaderNodeMapping")
    sc.inputs["Scale"].default_value = (6.0, 6.0, 0.25)
    nt.links.new(geo.outputs["Position"], sc.inputs["Vector"])
    nt.links.new(sc.outputs["Vector"], streak.inputs["Vector"])
    st = nt.nodes.new("ShaderNodeMapRange")
    st.inputs["From Min"].default_value = 0.6
    st.inputs["From Max"].default_value = 0.8
    st.inputs["To Max"].default_value = 0.22
    nt.links.new(streak.outputs["Fac"], st.inputs["Value"])
    blot = nt.nodes.new("ShaderNodeTexNoise")
    blot.inputs["Scale"].default_value = 3.5
    blot.inputs["Detail"].default_value = 8.0
    nt.links.new(geo.outputs["Position"], blot.inputs["Vector"])
    bl = nt.nodes.new("ShaderNodeMapRange")
    bl.inputs["From Min"].default_value = 0.35
    bl.inputs["From Max"].default_value = 0.7
    bl.inputs["To Min"].default_value = 0.3
    nt.links.new(blot.outputs["Fac"], bl.inputs["Value"])
    a = nt.nodes.new("ShaderNodeMath")
    a.operation = "MAXIMUM"
    nt.links.new(low.outputs["Result"], a.inputs[0])
    nt.links.new(up.outputs["Result"], a.inputs[1])
    a2 = nt.nodes.new("ShaderNodeMath")
    a2.operation = "MAXIMUM"
    nt.links.new(a.outputs["Value"], a2.inputs[0])
    nt.links.new(st.outputs["Result"], a2.inputs[1])
    k = nt.nodes.new("ShaderNodeMath")
    k.operation = "MULTIPLY"
    nt.links.new(a2.outputs["Value"], k.inputs[0])
    nt.links.new(bl.outputs["Result"], k.inputs[1])
    k2 = nt.nodes.new("ShaderNodeMath")
    k2.operation = "MULTIPLY"
    k2.inputs[1].default_value = 0.6
    nt.links.new(k.outputs["Value"], k2.inputs[0])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs["A"].default_value = b.inputs["Base Color"].default_value[:]
    mix.inputs["B"].default_value = RM.DUST
    nt.links.new(k2.outputs["Value"], mix.inputs["Factor"])
    nt.links.new(mix.outputs["Result"], b.inputs["Base Color"])
    return mat


def make_all() -> dict[str, bpy.types.Material]:
    m = dict(RM.make_all())
    m.update(
        {
            "box": _weathered(m["paint"]),  # the robot's bone paint, after a season outside
            "box_edge": m["paint_edge"],
            "panel": _panel(),
            "floor": _checker_plate(),
            "galv": bpy.data.materials.get("galvanised") or props.galvanised_material(),
            "timber": _plain("HUB_timber", "#6b5236", 0.85),
            "rope": _plain("HUB_rope", "#8d8a82", 0.9),
            "stake": _plain("HUB_stake", "#e8e5dc", 0.55),
            "estop_red": _plain("HUB_estop_red", "#b3191b", 0.35, coat=0.4),
            "estop_yellow": _plain("HUB_estop_yellow", "#e2b21f", 0.45),
            "screen": _plain("HUB_screen", "#06080a", 0.08, coat=1.0, emit="#1c2a33", strength=0.6),
            "led": _plain("HUB_led", "#fff4e6", 0.3, emit="#ffe9cf", strength=8.0),
            "led_dim": _plain("HUB_led_dim", "#fff4e6", 0.3, emit="#ffe9cf", strength=1.2),
            "status": _plain("HUB_status", "#2b6b3a", 0.3, emit="#4cd06a", strength=2.0),
            "tote": _plain("HUB_tote", "#7c7a74", 0.7),
            "dish": _plain("HUB_dish", "#eeece6", 0.45),
        }
    )
    return m
