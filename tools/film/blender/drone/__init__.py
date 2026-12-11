"""The overwatch drone for the hillside film: model, flight, downwash, close camera (bpy).

Entry point: `build_drone(scene, dock_name="drone_dock", launch_frame, land_frame, path=...)`.
"""

from .build import build_drone, ensure_dock

__all__ = ["build_drone", "ensure_dock"]
