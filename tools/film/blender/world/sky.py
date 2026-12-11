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
# scene went black. The haze colour converges, far away, to this sky's own radiance just above the
# far ridges (about 5 degrees up, measured in Blender 4.2 at dust 2.6): (0.27, 0.33, 0.31) at 90
# degrees from the sun, (0.44, 0.57, 0.55) opposite it, (1.43, 1.25, 0.90) at 30 degrees. So a far
# ridge melts into the sky behind it, while nearer ranges, where blue has scattered in first, read
# blue-grey (R3, R4 in the aerial reference set) and the side toward the sun reads warm.
# Green 1/e distance at the valley floor: 3 % at 100 m, 25 % at 1 km.
HAZE_DISTANCE = 3500.0
# Extinction per channel relative to green (Rayleigh-leaning): blue goes first, red last.
HAZE_SPECTRAL = (0.78, 1.0, 1.35)
# The haze thins with height above the valley floor (scale height, metres).
HAZE_FLOOR = 0.0
HAZE_SCALE_HEIGHT = 4000.0
HAZE_BASE = (0.14, 0.21, 0.22)
HAZE_BACK = (0.10, 0.12, 0.12)
HAZE_FORWARD = (4.5, 3.0, 1.33)
HAZE_G = 0.7
SUN_STRENGTH = 7.0
SUN_COLOR = (1.0, 0.72, 0.47)
SKY_STRENGTH = 0.11
# The sky as the camera sees it, over the sky that lights the scene. At 0.11 the horizon band came
# out darker than the sunlit grass; in every reference (R3, R5) it is brighter. Raising the light
# would change the close-ups, so only camera rays (and the haze, which must match them) get it,
# and only on the drone shots (key_camera_gain): the chase keeps the sky it was graded with.
SKY_CAMERA_GAIN = 1.3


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
        "ShaderNodeBackground",
        {"Color": sky_disc.outputs[0], "Strength": SKY_STRENGTH},
    )
    bg_cam.name = "sky_camera"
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
    gain = t.n("ShaderNodeValue")
    gain.name = "camera_gain"
    gain.outputs[0].default_value = 1.0  # key_camera_gain raises it on the drone shots
    # Optical depth along the camera ray: thinner with height (the aerosol is a valley-bottom layer,
    # so a far ridge top is clearer than the valley floor at the same range), and per channel:
    # blue is scattered most, so near and mid ranges go blue-grey first and far ones grey out.
    inc = t.n("ShaderNodeSeparateXYZ", {"Vector": geo.outputs["Incoming"]}).outputs[2]
    pz = t.n("ShaderNodeSeparateXYZ", {"Vector": geo.outputs["Position"]}).outputs[2]
    dist = cam.outputs["View Distance"]
    z_mean = t.math("ADD", pz, t.math("MULTIPLY", t.math("MULTIPLY", inc, dist), 0.5))
    thin = t.math(
        "EXPONENT",
        t.math(
            "DIVIDE",
            t.math("MAXIMUM", t.math("SUBTRACT", z_mean, HAZE_FLOOR), 0.0),
            -HAZE_SCALE_HEIGHT,
        ),
    )
    tau = t.math("MULTIPLY", t.math("DIVIDE", dist, HAZE_DISTANCE), thin)
    trans = [t.math("EXPONENT", t.math("MULTIPLY", tau, -k)) for k in HAZE_SPECTRAL]
    fac = t.math(
        "MULTIPLY", t.math("SUBTRACT", 1.0, trans[1]), path.outputs["Is Camera Ray"]
    )
    # Per-channel in-scatter relative to the green one the shader mix carries.
    rel = [
        t.math(
            "DIVIDE",
            t.math("SUBTRACT", 1.0, tr),
            t.math("MAXIMUM", t.math("SUBTRACT", 1.0, trans[1]), 1e-5),
        )
        for tr in trans
    ]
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
            "MULTIPLY",
            t.math(
                "ADD",
                t.math("ADD", HAZE_BASE[i], t.math("MULTIPLY", back, HAZE_BACK[i])),
                t.math("MULTIPLY", hg, HAZE_FORWARD[i]),
            ),
            t.math("MULTIPLY", rel[i], gain.outputs[0]),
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


def key_camera_gain(frames: list[int], weights: list[float]) -> None:
    """Fade SKY_CAMERA_GAIN in by a per-frame weight (1 on the drone shots, 0 on the chase), on the
    visible sky and on the haze together, so the chase keeps the sky it was graded with."""
    w = bpy.context.scene.world
    bg = w.node_tree.nodes["sky_camera"].inputs["Strength"]
    ng = bpy.data.node_groups.get("aerial_perspective")  # absent with --no-haze
    val = ng.nodes["camera_gain"].outputs[0] if ng else None
    prev = None
    for f, k in zip(frames, weights, strict=True):
        if prev is not None and abs(k - prev) < 1e-4:
            continue
        g = 1.0 + (SKY_CAMERA_GAIN - 1.0) * k
        bg.default_value = SKY_STRENGTH * g
        bg.keyframe_insert("default_value", frame=f)
        if val is not None:
            val.default_value = g
            val.keyframe_insert("default_value", frame=f)
        prev = k
    for tree in (w.node_tree, ng):
        if tree is not None and tree.animation_data and tree.animation_data.action:
            for fc in tree.animation_data.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"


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
