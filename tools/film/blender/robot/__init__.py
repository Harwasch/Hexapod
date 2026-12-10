"""Rangehand RH-07 for the hillside film: model, rig and motion (bpy).

Entry point: `build_robot(scene, timeline_path, world_path) -> root object`.
"""

from .build import bake_carried, build_robot

__all__ = ["bake_carried", "build_robot"]
