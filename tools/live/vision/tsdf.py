"""Replay adapter for an externally supplied release buildup/fusion.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Protocol

import numpy as np

from vision.surface import clockwise, rotated_lens
from vision.track import pose7

# Estimated geometry in buildup/shape.py at 5938d7f12.
ESTIMATED = 0.3


class Volume(Protocol):
    def integrate(
        self, pose: list[float], k: np.ndarray, depth_mm: np.ndarray, weight: float
    ) -> None: ...

    def dirty(self, limit: int) -> list[tuple[tuple[int, int, int], np.ndarray, np.ndarray]]: ...


def load_volume(source: Path) -> Volume:
    """Load the supplied Python wrapper and let it build its sibling fusion.cpp."""
    spec = importlib.util.spec_from_file_location("release_fusion", source)
    if spec is None or spec.loader is None:
        raise ValueError(f"Expected the path to fusion.py, got {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Fusion()


def integrate(
    volume: Volume, poses: dict[int, np.ndarray], depths: dict[int, np.ndarray], k: np.ndarray
) -> tuple[int, int]:
    """Integrate each matched raw packet in order, bypassing the photo selector."""
    count = turned = 0
    for stamp in sorted(depths.keys() & poses.keys()):
        camera, mm = poses[stamp], depths[stamp]
        try:
            volume.integrate(pose7(camera), k, mm, ESTIMATED)
        except ValueError as error:
            # 5938d7f12 checks width >=64 even in portrait. Rotate the exact
            # same rays in the bench only, and report every affected frame.
            if mm.shape != (80, 60) or str(error) != "expected 64x48..256x192 uint16 depth":
                raise
            volume.integrate(
                pose7(clockwise(camera)),
                np.array(rotated_lens(k.tolist())),
                np.ascontiguousarray(np.rot90(mm, -1)),
                ESTIMATED,
            )
            turned += 1
        count += 1
    return count, turned


def mesh_vertices(volume: Volume) -> np.ndarray:
    """Drain the final surface once. The native net can allocate unused vertices."""
    points = []
    while batch := volume.dirty(96):
        for _, vertices, faces in batch:
            if len(faces):
                points.append(vertices[np.unique(faces)])
    if not points:
        raise ValueError("No TSDF surface after replay")
    return np.concatenate(points).astype(float)
