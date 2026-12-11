"""Rotor downwash on the grass and a faint dust ring, driven by the drone's height and thrust.

The grass is geometry-node instances (world/grass.py); this adds one more node modifier after
its scatter, so grass.py itself is unchanged. Per tuft, from the drone's origin:

    h  the drone's height above that tuft's base (local, so it follows the hillside)
    r  the tuft's horizontal distance from under the drone

The wash is full under WASH_FULL and gone over WASH_NONE, its footprint widens with h. Inside
it a tuft lies over away from the drone (most at the footprint's middle; straight under the
drone it is pressed down instead), with rings of stronger gusts travelling outward and a quick
flutter. "Thrust" (thrust over hover thrust, keyed per frame) gates it: no wash with the props
stopped.
"""

from __future__ import annotations

import math

import bmesh
import bpy
from world.nodes import Tree, geo_group, group_input

from . import spec

MODIFIER = "downwash"


def node_group() -> bpy.types.NodeTree:
    ng, t = geo_group("drone_downwash")
    group_input(ng, "Drone", "NodeSocketObject")
    group_input(ng, "Thrust", "NodeSocketFloat", 0.0, 0.0, 4.0)
    gi = t.n("NodeGroupInput")
    go = t.n("NodeGroupOutput")
    pos = t.n("GeometryNodeInputPosition").outputs[0]
    dr = t.n(
        "GeometryNodeObjectInfo",
        {"Object": gi.outputs["Drone"]},
        transform_space="ORIGINAL",
    )
    rel = t.vmath("SUBTRACT", pos, dr.outputs["Location"])
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": rel})
    flat = t.n(
        "ShaderNodeCombineXYZ", {"X": sep.outputs[0], "Y": sep.outputs[1]}
    ).outputs[0]
    r = t.vmath("LENGTH", flat, out=1)
    h = t.math("MAXIMUM", t.math("MULTIPLY", sep.outputs[2], -1.0), 0.0)
    hfac = t.map_range(h, spec.WASH_NONE, spec.WASH_FULL, interp="SMOOTHSTEP")
    foot = t.math("ADD", spec.WASH_RADIUS, t.math("MULTIPLY", h, spec.WASH_SPREAD))
    # Strength over the footprint: full inside 0.45 R, gone by 1.4 R.
    rfac = t.map_range(
        r,
        t.math("MULTIPLY", foot, 1.4),
        t.math("MULTIPLY", foot, 0.45),
        interp="SMOOTHSTEP",
    )
    thrust = t.math("MINIMUM", gi.outputs["Thrust"], 1.4)
    k = t.math("MULTIPLY", t.math("MULTIPLY", hfac, rfac), thrust)
    # Rings of gusts running outward at ~1.6 m/s (wavelength 0.45 m, 3.5 Hz), plus a flutter.
    time = t.n("GeometryNodeInputSceneTime").outputs["Seconds"]
    phase = t.math(
        "SUBTRACT",
        t.math("MULTIPLY", r, 2 * math.pi / 0.45),
        t.math("MULTIPLY", time, 2 * math.pi * 3.5),
    )
    ring = t.math("ADD", 0.5, t.math("MULTIPLY", t.math("SINE", phase), 0.5))
    flut = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": pos,
            "W": t.math("MULTIPLY", time, 6.0),
            "Scale": 5.0,
            "Detail": 1.0,
        },
        noise_dimensions="4D",
    ).outputs[0]
    # Lie-over angle: rises from the centre (pressed straight down there) to ~55 degrees.
    centre = t.map_range(
        r, 0.0, t.math("MULTIPLY", foot, 0.45), 0.25, 1.0, interp="SMOOTHSTEP"
    )
    gust = t.math("ADD", 0.8, t.math("MULTIPLY", ring, 0.25))
    angle = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", t.math("MULTIPLY", k, centre), gust),
        math.radians(55),
    )
    angle = t.math(
        "ADD",
        angle,
        t.math("MULTIPLY", t.math("SUBTRACT", flut, 0.5), t.math("MULTIPLY", k, 0.35)),
    )
    # Tilt the tuft's top away from the drone: about z x r_hat.
    axis = t.vmath("CROSS_PRODUCT", (0.0, 0.0, 1.0), t.vmath("NORMALIZE", flat))
    rot = t.n(
        "FunctionNodeAxisAngleToRotation", {"Axis": axis, "Angle": angle}
    ).outputs[0]
    # Pressed down: shorter under the drone and where the gust ring passes.
    squash = t.math(
        "SUBTRACT",
        1.0,
        t.math("MULTIPLY", k, t.math("ADD", 0.15, t.math("MULTIPLY", ring, 0.12))),
    )
    sc = t.n("ShaderNodeCombineXYZ", {"X": 1.0, "Y": 1.0, "Z": squash}).outputs[0]
    scaled = t.n(
        "GeometryNodeScaleInstances",
        {"Instances": gi.outputs[0], "Scale": sc, "Center": pos, "Local Space": True},
    )
    turned = t.n(
        "GeometryNodeRotateInstances",
        {
            "Instances": scaled.outputs[0],
            "Rotation": rot,
            "Pivot Point": pos,
            "Local Space": False,
        },
    )
    t.link(turned.outputs[0], go.inputs[0])
    return ng


def attach(grass: bpy.types.Object, drone: bpy.types.Object) -> bpy.types.NodesModifier:
    """Add the downwash after the grass's scatter (the last modifier)."""
    ng = node_group()
    mod = grass.modifiers.new(MODIFIER, "NODES")
    mod.node_group = ng
    ids = {
        it.name: it.identifier
        for it in ng.interface.items_tree
        if it.item_type == "SOCKET" and it.in_out == "INPUT"
    }
    mod[ids["Drone"]] = drone
    grass["downwash_ids"] = ids
    return mod


def key_thrust(grass: bpy.types.Object, frames, thrust) -> None:
    ident = grass["downwash_ids"]["Thrust"]
    path = f'modifiers["{MODIFIER}"]["{ident}"]'
    prev = None
    mod = grass.modifiers[MODIFIER]
    for f, v in zip(frames, thrust):
        v = round(float(v), 4)
        if prev is not None and v == prev:
            continue
        mod[ident] = v
        grass.keyframe_insert(path, frame=int(f))
        prev = v
    _linear(grass)


# ---------------------------------------------------------------------------------------------
# Dust


def _dust_material() -> bpy.types.Material:
    """Dry soil and chaff lifted by the wash: a thin volume, its density from the object's
    "dust" property (keyed) times churning noise, softest at the ring's edges."""
    mat = bpy.data.materials.new("DR_dust")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    t = Tree(nt)
    out = t.n("ShaderNodeOutputMaterial")
    vol = t.n("ShaderNodeVolumePrincipled")
    vol.inputs["Color"].default_value = (0.42, 0.34, 0.24, 1.0)
    vol.inputs["Anisotropy"].default_value = 0.35
    attr = t.n("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name="dust")
    co = t.n("ShaderNodeTexCoord")
    time = t.n("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name="dust_t")
    noise = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": co.outputs["Object"],
            "W": time.outputs["Fac"],
            "Scale": 3.5,
            "Detail": 4.0,
            "Roughness": 0.6,
        },
        noise_dimensions="4D",
    )
    puff = t.map_range(noise.outputs["Fac"], 0.42, 0.75)
    # Fade at the volume's surface: generated coords are 0..1 across the torus's box.
    gen = t.n("ShaderNodeSeparateXYZ", {"Vector": co.outputs["Generated"]})
    vz = t.math(
        "SUBTRACT",
        1.0,
        t.math(
            "ABSOLUTE", t.math("SUBTRACT", t.math("MULTIPLY", gen.outputs[2], 2.0), 1.0)
        ),
    )
    dens = t.math("MULTIPLY", t.math("MULTIPLY", puff, attr.outputs["Fac"]), vz)
    t.link(t.math("MULTIPLY", dens, 0.9), vol.inputs["Density"])
    t.link(vol.outputs[0], out.inputs["Volume"])
    return mat


def dust_ring(coll, name: str = "drone_dust") -> bpy.types.Object:
    """A unit torus (major radius 1) the build scales and keys under the drone."""
    bm = bmesh.new()
    n, m = 64, 16
    rows = []
    for i in range(n):
        a = 2 * math.pi * i / n
        row = []
        for j in range(m):
            b = 2 * math.pi * j / m
            rr = 1.0 + 0.32 * math.cos(b)
            row.append(
                bm.verts.new((rr * math.cos(a), rr * math.sin(a), 0.32 * math.sin(b)))
            )
        rows.append(row)
    for i in range(n):
        for j in range(m):
            a, b = rows[i][j], rows[(i + 1) % n][j]
            c, d = rows[(i + 1) % n][(j + 1) % m], rows[i][(j + 1) % m]
            bm.faces.new((a, b, c, d))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(bpy.data.materials.get("DR_dust") or _dust_material())
    ob = bpy.data.objects.new(name, me)
    ob.visible_shadow = False
    coll.objects.link(ob)
    return ob


def key_dust(
    ob: bpy.types.Object, frames, centers, heights, thrust, fps: int = 24
) -> None:
    """Key the ring per frame: on the ground under the drone, wider and fainter as it climbs."""
    for f, c, h, th in zip(frames, centers, heights, thrust):
        hf = max(
            0.0, min(1.0, (spec.WASH_NONE - h) / (spec.WASH_NONE - spec.WASH_FULL))
        )
        dust = 0.0 if th <= 0.05 else min(1.0, th) * hf * hf * 0.6
        rad = 0.65 + 0.75 * max(h, 0.0)
        ob.location = (c[0], c[1], c[2] + 0.28)
        ob.scale = (rad, rad, 0.9)
        ob["dust"] = dust
        ob["dust_t"] = f / fps * 1.5
        ob.keyframe_insert("location", frame=int(f))
        ob.keyframe_insert("scale", frame=int(f))
        ob.keyframe_insert('["dust"]', frame=int(f))
        ob.keyframe_insert('["dust_t"]', frame=int(f))
        ob.hide_render = dust <= 1e-3
        ob.keyframe_insert("hide_render", frame=int(f))
    _linear(ob)


def _linear(ob) -> None:
    for fc in ob.animation_data.action.fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = (
                "CONSTANT" if fc.data_path.startswith("hide") else "LINEAR"
            )
