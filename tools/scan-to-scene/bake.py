"""Blender 4.2. Preserve OpenMVS UVs on decimation and transfer high poly normals."""

import sys
from pathlib import Path

import bpy


def bake(source, out):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(
        filepath=str(source), use_split_objects=False, use_split_groups=False
    )
    high = bpy.context.active_object
    if not high or not high.data.uv_layers:
        raise ValueError("missing high resolution UVs")
    low = high.copy()
    low.data = high.data.copy()
    bpy.context.collection.objects.link(low)
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    decimate = low.modifiers.new("Display mesh", "DECIMATE")
    decimate.ratio = 0.25
    decimate.use_collapse_triangulate = True
    bpy.ops.object.modifier_apply(modifier=decimate.name)
    targets = []
    for slot in low.material_slots:
        texture = next(
            n.image
            for n in slot.material.node_tree.nodes
            if n.type == "TEX_IMAGE" and n.image
        )
        path = Path(bpy.path.abspath(texture.filepath))
        mat = bpy.data.materials.new(slot.name + " PBR")
        slot.material = mat
        mat.use_nodes = True
        tree = mat.node_tree
        shader = tree.nodes.get("Principled BSDF")
        for suffix, socket in [("albedo", "Base Color"), ("roughness", "Roughness")]:
            node = tree.nodes.new("ShaderNodeTexImage")
            node.image = bpy.data.images.load(str(path.with_suffix(f".{suffix}.png")))
            if suffix == "roughness":
                node.image.colorspace_settings.name = "Non-Color"
            tree.links.new(node.outputs["Color"], shader.inputs[socket])
        normal = tree.nodes.new("ShaderNodeTexImage")
        normal.image = bpy.data.images.new(path.stem + " normal", *texture.size)
        normal.image.colorspace_settings.name = "Non-Color"
        tree.nodes.active = normal
        targets.append((tree, shader, normal))
    if not targets:
        raise ValueError("no bake targets")
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    # One centimetre cage in the metric ARKit frame.
    high.select_set(True)
    bpy.ops.object.bake(
        type="NORMAL",
        normal_space="TANGENT",
        use_selected_to_active=True,
        cage_extrusion=0.01,
        max_ray_distance=0.02,
        margin=8,
    )
    for tree, shader, normal in targets:
        normal.image.pack()
        decode = tree.nodes.new("ShaderNodeNormalMap")
        tree.links.new(normal.outputs["Color"], decode.inputs["Color"])
        tree.links.new(decode.outputs["Normal"], shader.inputs["Normal"])
    bpy.data.objects.remove(high, do_unlink=True)
    bpy.ops.outliner.orphans_purge(do_recursive=True)
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"))
    bpy.ops.export_scene.gltf(
        filepath=str(out / "native.glb"), export_format="GLB", export_tangents=True
    )


if __name__ == "__main__":
    bake(*(Path(v).resolve() for v in sys.argv[sys.argv.index("--") + 1 :]))
