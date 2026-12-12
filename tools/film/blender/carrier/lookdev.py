"""Cheap look-dev stills of the carrier (Cycles CPU, low samples, denoised, half size):

- turntable: six views on a neutral ground, tiled into one sheet;
- hero: three-quarter, rack loaded with six hexapods, low warm sun;
- unload: parked on a small patch of the film's dry grass (world/grass.py tufts), the
  tail-lift down as a ramp, one hexapod walking down it and one already on the ground.

    blender -b --python tools/film/blender/carrier/lookdev.py -- OUT_DIR [samples] [--only NAME]
    [--quick]
"""

from __future__ import annotations

import math
import os
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from robot import model as robot_model
from robot import stage

from carrier import materials, model, spec

W, H = 960, 540  # half the film's 1920 x 1080


def _scene(samples: int):
    scene = stage.reset()
    stage.render_settings(scene, width=W, height=H, samples=samples)
    return scene


def neutral_ground(scene, size: float = 60.0) -> bpy.types.Object:
    bpy.ops.mesh.primitive_plane_add(size=size)
    g = bpy.context.active_object
    g.name = "CR_lookdev_ground"
    mat = bpy.data.materials.new("CR_lookdev_grey")
    mat.use_nodes = True
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.13, 0.125, 0.115, 1.0)
    b.inputs["Roughness"].default_value = 0.9
    g.data.materials.append(mat)
    return g


def turntable(out: str, samples: int, quick: bool = False) -> str:
    scene = _scene(samples)
    neutral_ground(scene)
    model.build(scene, payload="hexapods", lift="stowed")
    sun = stage.sky(scene, 40, 150, strength=0.9, sun_strength=3.5)
    views = 1 if quick else 6
    paths = []
    for k in range(views):
        a = math.radians(35 + k * 360 / 6)
        cam = stage.camera(scene, f"tt{k}", (8.2 * math.cos(a) - 0.4, 8.2 * math.sin(a), 2.6),
                           (-0.4, 0.0, 0.85), 50)
        sun.rotation_euler.z = a + math.radians(40) + math.pi / 2
        paths.append(stage.render_still(scene, cam, os.path.join(out, f"turntable_{k}.png")))
    return stage.contact_sheet(paths, 3, os.path.join(out, "turntable_sheet.png")) if views > 1 else paths[0]


def hero(out: str, samples: int) -> str:
    scene = _scene(samples)
    neutral_ground(scene)
    model.build(scene, payload="hexapods", lift="stowed", artic=math.radians(-12))
    stage.sky(scene, 14, 200, strength=0.45, sun_strength=5.5, warm=0.6)
    a = math.radians(-38)
    cam = stage.camera(scene, "hero", (5.4 * math.cos(a) - 0.3, 5.4 * math.sin(a), 1.35),
                       (-0.55, 0.0, 0.95), 40)
    return stage.render_still(scene, cam, os.path.join(out, "hero_loaded.png"))


def hillside(x: float, y: float) -> float:
    """A gentle cross-slope (about 8 %) with a soft swale, the carrier parked across it."""
    return 0.08 * y + 0.04 * math.sin(0.35 * x + 0.2) * math.cos(0.27 * y)


def _grass(scene, terrain, keep_out) -> None:
    """The film's dry-grass tufts scattered over the patch by a small geometry-nodes tree,
    thinned out of the carrier's and ramp's footprint (`keep_out`: centre x, y, half sizes)."""
    from world import grass

    src = bpy.data.collections.new("CR_tufts")
    scene.collection.children.link(src)
    grass.tufts(src)
    src.hide_render = True
    ng = bpy.data.node_groups.new("CR_scatter", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    N = ng.nodes
    gi, go = N.new("NodeGroupInput"), N.new("NodeGroupOutput")
    dist = N.new("GeometryNodeDistributePointsOnFaces")
    dist.inputs["Density"].default_value = 90.0
    dist.inputs["Seed"].default_value = 3
    ng.links.new(gi.outputs[0], dist.inputs["Mesh"])
    # Thin out of the footprint: delete points inside the keep-out box.
    pos = N.new("GeometryNodeInputPosition")
    sep = N.new("ShaderNodeSeparateXYZ")
    ng.links.new(pos.outputs[0], sep.inputs[0])
    cx, cy, hx, hy = keep_out

    def inside(sock, c, h):
        sub = N.new("ShaderNodeMath")
        sub.operation = "SUBTRACT"
        ng.links.new(sock, sub.inputs[0])
        sub.inputs[1].default_value = c
        ab = N.new("ShaderNodeMath")
        ab.operation = "ABSOLUTE"
        ng.links.new(sub.outputs[0], ab.inputs[0])
        lt = N.new("ShaderNodeMath")
        lt.operation = "LESS_THAN"
        ng.links.new(ab.outputs[0], lt.inputs[0])
        lt.inputs[1].default_value = h
        return lt.outputs[0]

    both = N.new("ShaderNodeMath")
    both.operation = "MULTIPLY"
    ng.links.new(inside(sep.outputs[0], cx, hx), both.inputs[0])
    ng.links.new(inside(sep.outputs[1], cy, hy), both.inputs[1])
    rnd = N.new("FunctionNodeRandomValue")
    rnd.data_type = "FLOAT"
    rnd.inputs["Seed"].default_value = 11
    keep = N.new("ShaderNodeMath")
    keep.operation = "MULTIPLY"
    ng.links.new(both.outputs[0], keep.inputs[0])
    gt = N.new("ShaderNodeMath")
    gt.operation = "GREATER_THAN"
    ng.links.new(rnd.outputs[1], gt.inputs[0])
    gt.inputs[1].default_value = 0.25  # a few flattened tufts survive under the vehicle
    ng.links.new(gt.outputs[0], keep.inputs[1])
    dele = N.new("GeometryNodeDeleteGeometry")
    dele.domain = "POINT"
    ng.links.new(dist.outputs["Points"], dele.inputs["Geometry"])
    ng.links.new(keep.outputs[0], dele.inputs["Selection"])
    ci = N.new("GeometryNodeCollectionInfo")
    ci.inputs["Collection"].default_value = src
    ci.inputs["Separate Children"].default_value = True
    ci.inputs["Reset Children"].default_value = True
    inst = N.new("GeometryNodeInstanceOnPoints")
    inst.inputs["Pick Instance"].default_value = True
    ng.links.new(dele.outputs[0], inst.inputs["Points"])
    ng.links.new(ci.outputs[0], inst.inputs["Instance"])
    rot = N.new("FunctionNodeRandomValue")
    rot.data_type = "FLOAT_VECTOR"
    rot.inputs["Min"].default_value = (-0.15, -0.15, 0.0)
    rot.inputs["Max"].default_value = (0.15, 0.15, 6.283)
    ng.links.new(rot.outputs[0], inst.inputs["Rotation"])
    sc = N.new("FunctionNodeRandomValue")
    sc.data_type = "FLOAT"
    sc.inputs[2].default_value = 0.7
    sc.inputs[3].default_value = 1.35
    ng.links.new(sc.outputs[1], inst.inputs["Scale"])
    idx = N.new("FunctionNodeRandomValue")
    idx.data_type = "INT"
    idx.inputs[4].default_value = 0
    idx.inputs[5].default_value = len(src.objects) - 1
    ng.links.new(idx.outputs[2], inst.inputs["Instance Index"])
    join = N.new("GeometryNodeJoinGeometry")
    ng.links.new(gi.outputs[0], join.inputs[0])
    ng.links.new(inst.outputs[0], join.inputs[0])
    ng.links.new(join.outputs[0], go.inputs[0])
    mod = terrain.modifiers.new("grass", "NODES")
    mod.node_group = ng


def unload(out: str, samples: int, grass: bool = True) -> str:
    scene = _scene(samples)
    terrain = stage.ground(scene, size=26.0, height=hillside, res=130)
    # Park level-ish: sit the carrier on the terrain under its joint, turned along the
    # contour (the cross-slope runs along the carrier's y).
    z0 = hillside(0.0, 0.0)
    slope = math.atan(0.08)
    c = model.build(scene, (0.0, 0.0, z0), 0.0, payload="hexapods", skip=(1,), lift="ramp")
    c.root.rotation_euler = (slope, 0.0, 0.0)
    # One hexapod halfway down the ramp, nose first; one on the grass already.
    m = materials.make_all()
    ang = spec.ramp_angle()
    hinge = Vector((spec.LIFT_X - 0.05, 0.0, spec.DECK_Z))
    along = 0.95  # metres down the ramp from the hinge
    rot_c = c.root.matrix_world.to_3x3()
    on_ramp = hinge + Vector((-math.cos(ang), 0, -math.sin(ang))) * along
    nrm_local = Vector((-math.sin(ang), 0, math.cos(ang)))
    body_local = (Matrix.Translation(on_ramp + nrm_local * (robot_model.spec.CENTER_HEIGHT - 0.01))
                  @ Matrix.Rotation(math.pi, 4, "Z") @ Matrix.Rotation(-ang, 4, "Y"))
    r1 = robot_model.build_model(scene.collection, m, name="Rangehand_ramp", dock=False)
    model.stand_on(r1, c.root.matrix_world @ body_local, tuple(rot_c @ nrm_local))
    r2 = robot_model.build_model(scene.collection, m, name="Rangehand_grass", dock=False)
    gx, gy = -4.1, -0.7
    gz = hillside(gx, gy)
    body = (Matrix.Translation((gx, gy, gz + robot_model.spec.CENTER_HEIGHT - 0.01))
            @ Matrix.Rotation(slope, 4, "X") @ Matrix.Rotation(math.radians(200), 4, "Z"))
    model.stand_on(r2, body, (0.0, -math.sin(slope), math.cos(slope)))
    if grass:
        _grass(scene, terrain, (-0.95, 0.0, 2.75, 0.95))
    stage.sky(scene, 16, 150, strength=0.5, sun_strength=5.0, warm=0.55)
    a = math.radians(-142)
    cam = stage.camera(scene, "unload", (6.6 * math.cos(a) - 1.4, 6.6 * math.sin(a), z0 + 1.5),
                       (-1.9, -0.2, z0 + 0.55), 35)
    return stage.render_still(scene, cam, os.path.join(out, "unload_hillside.png"))


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    flags = [a for a in argv if a.startswith("--")]
    pos = [a for a in argv if not a.startswith("--") and (argv.index(a) == 0 or argv[argv.index(a) - 1] != "--only")]
    only = argv[argv.index("--only") + 1] if "--only" in argv else None
    out = pos[0] if pos else os.path.expanduser("~/.cache/hex-film/carrier-lookdev")
    samples = int(pos[1]) if len(pos) > 1 else 24
    quick = "--quick" in flags
    if quick:
        global W, H
        W, H = 480, 270
    jobs = {"turntable": lambda: turntable(out, samples, quick), "hero": lambda: hero(out, samples),
            "unload": lambda: unload(out, samples, grass="--no-grass" not in flags)}
    for name, job in jobs.items():
        if only is None or only == name:
            print("wrote", job())


if __name__ == "__main__":
    main()
