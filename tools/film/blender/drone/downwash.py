"""Rotor downwash on the grass, driven by the drone's height and thrust.

The grass is geometry-node instances (world/grass.py); this adds one more node modifier after
its scatter, so grass.py itself is unchanged. Per tuft, from the drone's origin:

    h  the drone's height above that tuft's base (local, so it follows the hillside)
    r  the tuft's horizontal distance from under the drone

The wash is full under WASH_FULL and gone over WASH_NONE, its footprint widens with h. Inside
it a tuft leans away from the drone, radially, keeping its full height (so the field stays
dense and shows more stem, not soil): most at the footprint's middle, less straight under the
drone, with soft rings of stronger gusts travelling outward and a slight flutter. Both are slow
enough that the 180-degree shutter does not smear the tufts into streaks. "Thrust" (thrust over hover thrust, keyed per frame) gates it: no wash with the props
stopped.
"""

from __future__ import annotations

import math

import bpy
from world.nodes import geo_group, group_input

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
    # Rings of gusts running outward at ~1 m/s (wavelength 0.6 m, 1.6 Hz), plus a flutter.
    time = t.n("GeometryNodeInputSceneTime").outputs["Seconds"]
    phase = t.math(
        "SUBTRACT",
        t.math("MULTIPLY", r, 2 * math.pi / 0.6),
        t.math("MULTIPLY", time, 2 * math.pi * 1.6),
    )
    ring = t.math("ADD", 0.5, t.math("MULTIPLY", t.math("SINE", phase), 0.5))
    flut = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": pos,
            "W": t.math("MULTIPLY", time, 2.5),
            "Scale": 5.0,
            "Detail": 1.0,
        },
        noise_dimensions="4D",
    ).outputs[0]
    # Lean: rises from the centre (the air comes straight down there) to ~50 degrees.
    centre = t.map_range(
        r, 0.0, t.math("MULTIPLY", foot, 0.45), 0.4, 1.0, interp="SMOOTHSTEP"
    )
    gust = t.math("ADD", 0.85, t.math("MULTIPLY", ring, 0.15))
    angle = t.math(
        "MULTIPLY",
        t.math("MULTIPLY", t.math("MULTIPLY", k, centre), gust),
        math.radians(50),
    )
    angle = t.math(
        "ADD",
        angle,
        t.math("MULTIPLY", t.math("SUBTRACT", flut, 0.5), t.math("MULTIPLY", k, 0.2)),
    )
    # Tilt the tuft's top away from the drone: about z x r_hat.
    axis = t.vmath("CROSS_PRODUCT", (0.0, 0.0, 1.0), t.vmath("NORMALIZE", flat))
    rot = t.n(
        "FunctionNodeAxisAngleToRotation", {"Axis": axis, "Angle": angle}
    ).outputs[0]
    # A tuft blown over keeps its length; only a touch shorter where the air is strongest.
    squash = t.math("SUBTRACT", 1.0, t.math("MULTIPLY", k, 0.05))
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


def _linear(ob) -> None:
    for fc in ob.animation_data.action.fcurves:
        for kp in fc.keyframe_points:
            kp.interpolation = (
                "CONSTANT" if fc.data_path.startswith("hide") else "LINEAR"
            )
