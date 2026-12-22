"""Blender 4.2 bridge. Run only in the job namespace with --disable-autoexec."""

import struct
import sys
from pathlib import Path

import bpy  # type: ignore[import-not-found]


def srgb(linear: float) -> int:
    v = max(0, min(linear, 1))
    return round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055))


def convert(source: Path, target: Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if source.suffix == ".glb":
        bpy.ops.import_scene.gltf(filepath=str(source))
    elif source.suffix in {".usd", ".usda", ".usdc"}:
        bpy.ops.wm.usd_import(filepath=str(source))
    elif source.suffix == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    else:
        raise ValueError("expected GLB, USD or Blend")
    if target.suffix == ".glb":
        bpy.ops.export_scene.gltf(filepath=str(target), export_format="GLB")
        return
    if target.suffix in {".usd", ".usda", ".usdc"}:
        bpy.ops.wm.usd_export(filepath=str(target))
        return
    graph = bpy.context.evaluated_depsgraph_get()
    with target.open("wb") as out:
        for instance in graph.object_instances:
            obj = instance.object
            if obj.type != "MESH":
                continue
            mesh = obj.to_mesh()
            mesh.calc_loop_triangles()
            for tri in mesh.loop_triangles:
                material = mesh.materials[tri.material_index] if mesh.materials else None
                color = material.diffuse_color if material else (0.5,) * 3
                if material and material.node_tree:
                    for node in material.node_tree.nodes:
                        if node.type == "BSDF_PRINCIPLED":
                            color = node.inputs["Base Color"].default_value
                for index in tri.vertices:
                    x, y, z = instance.matrix_world @ mesh.vertices[index].co
                    out.write(struct.pack("<3f4B", x, z, -y, *map(srgb, color[:3]), 255))
            obj.to_mesh_clear()


if __name__ == "__main__":
    src, dst = sys.argv[sys.argv.index("--") + 1 :]
    convert(Path(src).resolve(), Path(dst).resolve())
