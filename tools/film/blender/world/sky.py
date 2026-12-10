"""Low golden sun, Nishita sky and the haze that layers the far ridges.

The sun lamp carries the light (sharp, cheap to sample); the sky's own sun disc is shown to camera
rays only, so the sun is in frame on the backlit chase without being counted twice. A homogeneous
haze volume over the land gives real aerial perspective: each ridge paler than the one before it,
and light shafts through the oaks when the camera looks toward the sun.
"""

from __future__ import annotations

import math

import bpy

from .data import Timeline
from .nodes import Tree, new_material

# Haze: extinction per metre. 1/7000 gives about 13 % at 1 km and 60 % at 6.5 km.
HAZE_DENSITY = 1.0 / 7000.0
HAZE_TOP = 700.0
# Measured on a flat white plane (Blender 4.2, this sky): sun 0.64 vs sky 0.26, so the low sun
# gives about 2.4x the sky's light on level ground and much more on slopes facing it; clear,
# dry late-summer air. (At 4.2 / 0.32 the sky gave twice the sun and the hillside read overcast.)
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


def haze(
    col: bpy.types.Collection,
    center=(0.0, 0.0),
    half: float = 7200.0,
    bottom: float = -200.0,
):
    me = bpy.data.meshes.new("haze")
    x0, x1 = center[0] - half, center[0] + half
    y0, y1 = center[1] - half, center[1] + half
    v = [(x, y, z) for z in (bottom, HAZE_TOP) for y in (y0, y1) for x in (x0, x1)]
    f = [
        (0, 2, 3, 1),
        (4, 5, 7, 6),
        (0, 1, 5, 4),
        (2, 6, 7, 3),
        (0, 4, 6, 2),
        (1, 3, 7, 5),
    ]
    me.from_pydata(v, [], f)
    import bmesh

    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("haze", me)
    col.objects.link(ob)
    mat, t = new_material("haze")
    out = t.n("ShaderNodeOutputMaterial")
    vol = t.n(
        "ShaderNodeVolumePrincipled",
        {
            "Color": (0.86, 0.84, 0.82, 1.0),
            "Density": HAZE_DENSITY,
            "Anisotropy": 0.62,
            "Absorption Color": (0.0, 0.0, 0.0, 1.0),
        },
    )
    t.link(vol.outputs[0], out.inputs["Volume"])
    mat.cycles.homogeneous_volume = True
    mat.cycles.volume_sampling = "DISTANCE"
    me.materials.append(mat)
    ob.visible_shadow = True
    return ob


def build(tl: Timeline, col: bpy.types.Collection, with_haze: bool = True) -> dict:
    world_shader(tl)
    sun = sun_lamp(tl, col)
    out = {"sun": sun}
    if with_haze:
        out["haze"] = haze(col)
    return out
