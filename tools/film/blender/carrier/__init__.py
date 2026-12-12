"""The Rangehand field carrier for the film: model, finishes and look-dev (bpy).

Entry point: `build_carrier(scene, location, heading, payload="hexapods", ...) -> root object`.
Every number lives in spec.py (pure Python); the design is argued in DESIGN.md.
"""

from .model import build, build_carrier

__all__ = ["build", "build_carrier"]
