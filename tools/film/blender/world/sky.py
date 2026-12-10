"""Low golden sun, Nishita sky and the aerial perspective that layers the far ridges.

The sun lamp carries the light (sharp, cheap to sample); the sky's own sun disc is shown to camera
rays only, so the sun is in frame on the backlit chase without being counted twice. Haze is a
camera-ray mix in every surface material, coloured from this sky's own horizon (forward glow
toward the low sun included), so each ridge is paler than the one before it, noise-free.
"""

from __future__ import annotations

import math

import bpy

from .data import Timeline
from .nodes import Tree

# Aerial perspective, as a camera-ray mix in every surface material (see aerial_group). A real
# volume could not work here: the camera is inside it, so either the low sun's 2 km slant path
# through it darkened the hill, or (visible to camera rays only) shadow rays never left it and the
# scene went black. Haze light per unit path, fitted to this sky's own horizon radiance measured
# at 2 degrees up (Blender 4.2): 0.22 at 90 degrees from the sun, 0.34 opposite it, 1.48 at 30
# and 5.7 at 8 degrees, so far ridges fade into the horizon sky exactly.
HAZE_DISTANCE = 3500.0  # 1/e distance: 3 % at 100 m, 25 % at 1 km, 82 % at 6 km
HAZE_BASE = (0.22, 0.21, 0.15)
HAZE_BACK = (0.12, 0.14, 0.11)
HAZE_FORWARD = (4.5, 3.0, 1.33)
HAZE_G = 0.7
SUN_STRENGTH = 7.0
SUN_COLOR = (1.0, 0.72, 0.47)
SKY_STRENGTH = 0.11


def world_shader(tl: Timeline) -> bpy.types.World:
    w = bpy.data.worlds.get("hillside") or bpy.data.worlds.new("hillside")
    bpy.context.scene.world = w
    w.use_nodes = True
    t = Tree(w.node_tree)
    t.nodes.clear()
    out = t.n("ShaderNodeOutputWorld")
    elev = tl.sun_elevation
    # Nishita's sun_rotation is a compass azimuth: 0 puts the sun toward +Y, 90 degrees toward +X
    # (measured in Blender 4.2).
    rot = tl.sun_azimuth

    def nishita(disc: bool):
        return t.n(
            "ShaderNodeTexSky",
            sky_type="NISHITA",
            sun_disc=disc,
            sun_size=math.radians(0.6),
            sun_intensity=0.6,
            sun_elevation=elev,
            sun_rotation=rot,
            altitude=150.0,
            air_density=1.0,
            dust_density=2.6,
            ozone_density=1.0,
        )

    sky = nishita(False)
    sky_disc = nishita(True)
    path = t.n("ShaderNodeLightPath")
    bg = t.n(
        "ShaderNodeBackground", {"Color": sky.outputs[0], "Strength": SKY_STRENGTH}
    )
    bg_cam = t.n(
        "ShaderNodeBackground", {"Color": sky_disc.outputs[0], "Strength": SKY_STRENGTH}
    )
    mix = t.n("ShaderNodeMixShader", {"Fac": path.outputs["Is Camera Ray"]})
    t.link(bg.outputs[0], mix.inputs[1])
    t.link(bg_cam.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], out.inputs["Surface"])
    return w


def sun_lamp(tl: Timeline, col: bpy.types.Collection) -> bpy.types.Object:
    data = bpy.data.lights.new("sun", "SUN")
    data.energy = SUN_STRENGTH
    data.color = SUN_COLOR
    data.angle = math.radians(0.55)
    ob = bpy.data.objects.new("sun", data)
    col.objects.link(ob)
    d = tl.sun_dir
    # A sun lamp shines along its -Z: point -Z away from the sun.
    ob.rotation_mode = "QUATERNION"
    from mathutils import Vector

    ob.rotation_quaternion = Vector((-d[0], -d[1], -d[2])).to_track_quat("-Z", "Y")
    return ob


def aerial_group(tl: Timeline) -> bpy.types.NodeTree:
    """Shader group: Surface in, the same surface seen through the haze out (camera rays only)."""
    ng = bpy.data.node_groups.get("aerial_perspective")
    if ng:
        return ng
    ng = bpy.data.node_groups.new("aerial_perspective", "ShaderNodeTree")
    ng.interface.new_socket("Surface", in_out="INPUT", socket_type="NodeSocketShader")
    ng.interface.new_socket("Surface", in_out="OUTPUT", socket_type="NodeSocketShader")
    t = Tree(ng)
    gi = t.n("NodeGroupInput")
    go = t.n("NodeGroupOutput")
    cam = t.n("ShaderNodeCameraData")
    geo = t.n("ShaderNodeNewGeometry")
    path = t.n("ShaderNodeLightPath")
    trans = t.math(
        "EXPONENT", t.math("DIVIDE", cam.outputs["View Distance"], -HAZE_DISTANCE)
    )
    fac = t.math(
        "MULTIPLY", t.math("SUBTRACT", 1.0, trans), path.outputs["Is Camera Ray"]
    )
    # cos of the angle between the view ray (camera -> surface) and the sun.
    view = t.vmath("SCALE", geo.outputs["Incoming"], None)
    view.node.inputs["Scale"].default_value = -1.0
    cos = t.vmath("DOT_PRODUCT", view, tuple(tl.sun_dir), out=1)
    g = HAZE_G
    denom = t.math(
        "POWER", t.math("SUBTRACT", 1 + g * g, t.math("MULTIPLY", cos, 2 * g)), 1.5
    )
    hg = t.math("DIVIDE", (1 - g * g) / (4 * math.pi), denom)
    back = t.math("MULTIPLY", t.math("SUBTRACT", 1.0, cos), 0.5)

    def channel(i):
        return t.math(
            "ADD",
            t.math("ADD", HAZE_BASE[i], t.math("MULTIPLY", back, HAZE_BACK[i])),
            t.math("MULTIPLY", hg, HAZE_FORWARD[i]),
        )

    col = t.n(
        "ShaderNodeCombineColor",
        {"Red": channel(0), "Green": channel(1), "Blue": channel(2)},
    ).outputs[0]
    em = t.n("ShaderNodeEmission", {"Color": col, "Strength": 1.0})
    mix = t.n("ShaderNodeMixShader", {"Fac": fac})
    t.link(gi.outputs[0], mix.inputs[1])
    t.link(em.outputs[0], mix.inputs[2])
    t.link(mix.outputs[0], go.inputs[0])
    return ng


def apply_aerial(tl: Timeline, materials) -> int:
    """Insert the aerial-perspective group before the surface output of each material."""
    ng = aerial_group(tl)
    n = 0
    for mat in materials:
        if not mat.use_nodes:
            continue
        nt = mat.node_tree
        outs = [nd for nd in nt.nodes if nd.type == "OUTPUT_MATERIAL"]
        if not outs or not outs[0].inputs["Surface"].links:
            continue
        if any(nd.type == "GROUP" and nd.node_tree == ng for nd in nt.nodes):
            continue
        link = outs[0].inputs["Surface"].links[0]
        src = link.from_socket
        nt.links.remove(link)
        grp = nt.nodes.new("ShaderNodeGroup")
        grp.node_tree = ng
        nt.links.new(src, grp.inputs[0])
        nt.links.new(grp.outputs[0], outs[0].inputs["Surface"])
        n += 1
    return n


def build(tl: Timeline, col: bpy.types.Collection) -> dict:
    world_shader(tl)
    sun = sun_lamp(tl, col)
    return {"sun": sun}
