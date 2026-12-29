"""Single-writer sparse TSDF. Drain until dirty() returns [] before saving.

Storage bricks are 'block' voxels wide. Publication always uses a second,
fixed 6-cell grid: key = floor(lower grid edge endpoint / 6). Surface nets
need at most 7^3 shared cell vertices and 3*6^3 quads per key. Even the
checkerboard fits v1: 22 + 12*343 + 6*1296 = 11,914 bytes. Each net reads
the same one-sample halo on both sides, including across storage bricks.
"""

from __future__ import annotations

import ctypes as ct
import functools
import math
import struct
import subprocess
import tempfile
import threading
import warnings
import weakref
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from protocol import Packet

# Only near, high-confidence returns are allowed to change trusted voxels.
# Smooth medium-confidence repeatability drops to about half past 2.5 m.
MAX_DEPTH_M = 3.5
FAR_DEPTH_M = 6.0
MEDIUM_DEPTH_M = 2.5
MIN_DEPTH_M = 0.15
MIN_PIXELS = 12  # reject isolated returns before they can accumulate weight
MIN_COSINE = 0.30
Mesh = tuple[tuple[int, int, int], np.ndarray, np.ndarray]


@functools.cache
def _native() -> ct.CDLL:
    # The scene image carries the precompiled library. Source checkouts build
    # once per process in a private directory, never in the source tree.
    path = Path(__file__).with_name("_fusion.so")
    if path.exists():
        lib = ct.CDLL(str(path))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / path.name
            subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-O3",
                    "-shared",
                    "-fPIC",
                    Path(__file__).with_suffix(".cpp"),
                    "-o",
                    output,
                ],
                check=True,
            )
            lib = ct.CDLL(str(output))
    ptr = ct.c_void_p
    lib.create_volume.argtypes = [ct.c_float, ct.c_int]
    lib.create_volume.restype = ptr
    lib.destroy_volume.argtypes = [ptr]
    lib.destroy_volume.restype = None
    lib.integrate_volume.argtypes = [ptr, ptr, ptr, ptr, ct.c_int, ct.c_int, ct.c_float]
    lib.fill_volume.argtypes = [ptr, ct.c_uint64, ptr, ct.c_int]
    lib.next_mesh.argtypes = [ptr, ptr, ptr, ptr]
    return lib


def _trusted(depth: np.ndarray, pixels: np.ndarray, maximum: float = MAX_DEPTH_M) -> np.ndarray:
    fx, fy, cx, cy = pixels
    z = depth.astype(np.float32, order="C") / 1000
    kernel = np.ones((3, 3), np.uint8)
    # One rejected confidence pixel otherwise erases its eight neighbours
    # too. Interpolate only a fully enclosed pinhole on a consistent patch,
    # in a single pass so an opening or a depth edge cannot grow shut.
    ring = kernel.copy()
    ring[1, 1] = 0
    near = cv2.erode(z, ring, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    high = cv2.dilate(z, kernel)
    holes = (z == 0) & (near >= MIN_DEPTH_M) & (high - near <= 0.03)
    z[holes] = cv2.blur(z, (3, 3))[holes] * (9 / 8)
    low = cv2.erode(z, kernel)
    # Invalidate both sides of a jump and the rim of remaining missing regions.
    good = (low >= MIN_DEPTH_M) & (high <= maximum) & (high - low <= 0.08 * z)
    # A single step can pass the relative spread check at long range.
    # Reject abrupt slope changes while retaining smooth tilted planes.
    good[1:-1, :] &= np.abs(np.diff(z, n=2, axis=0)) <= 0.05
    good[:, 1:-1] &= np.abs(np.diff(z, n=2, axis=1)) <= 0.05
    # Dot of the ray and the normal from the two pinhole tangents.
    h, w = z.shape
    x = (np.arange(w, dtype=np.float32) + 0.5 - cx) / fx
    y = ((np.arange(h, dtype=np.float32) + 0.5 - cy) / fy)[:, None]
    dy, dx = np.gradient(z)
    a, b = fx * dx, fy * dy
    norm2 = a * a + b * b + (z + x * a + y * b) ** 2
    good &= z * z >= MIN_COSINE**2 * norm2 * (1 + x * x + y * y)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(good.astype(np.uint8), connectivity=4)
    good &= np.asarray(stats)[np.asarray(labels, dtype=np.int32), cv2.CC_STAT_AREA] >= MIN_PIXELS
    if w >= 128 and h >= 96:
        # Recover one measured rim pixel from a supported interior. At low
        # resolution a single tap covers too much of the silhouette. Never
        # grow into a hole or restore the far side of a jump: the native
        # bilinear sampler needs an invalid tap between the two surfaces.
        cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
        support = cv2.dilate(np.where(good, z, 0), cross)
        nearest = cv2.erode(np.where(z > 0, z, np.inf), kernel)
        good |= (
            (z >= MIN_DEPTH_M)
            & ((low == 0) | (high - z > 0.05))
            & (z <= maximum)
            & (np.abs(z - support) <= 0.03)
            & (z - nearest <= 0.03)
        )
    z[~good] = 0
    return z


def _observations(
    depth: np.ndarray, pixels: np.ndarray, sure: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    # Filter trusted geometry independently. Otherwise a medium return can
    # influence a trusted hit via hole repair, edge support or interpolation.
    trusted = _trusted(np.where(sure, depth, 0), pixels)
    eligible = sure | (depth <= MEDIUM_DEPTH_M * 1000)
    extra = _trusted(np.where(eligible, depth, 0), pixels, FAR_DEPTH_M)
    # Never promote a measured medium pixel via the trusted pinhole repair.
    trusted[~sure & (depth > 0)] = 0
    # Preserve the original support requirements for near, sure hits.
    extra[~eligible | (depth == 0) | (sure & (depth <= MAX_DEPTH_M * 1000))] = 0
    kernel = np.ones((3, 3), np.uint8)
    # Require smooth local support for provisional evidence, even after
    # rim recovery. Relative spread alone admits large jumps at distance.
    extra[cv2.dilate(depth, kernel) - cv2.erode(depth, kernel) > 100] = 0
    z = np.where(trusted > 0, trusted, extra)
    strength = np.where(sure, 0.49 - 0.02 * (z - MAX_DEPTH_M), 0.16 / (0.5 + 0.6 * z))
    strength[trusted > 0] = 1
    return z, strength.astype(np.float32)


class Fusion:
    """Keep one instance per scene. Stop allocating new bricks at the memory cap.

    The volume holds at most 1 GiB of samples and two million packet records,
    including pending keys, plus at most 96 MiB for mesh candidates.
    See Volume::capacity. Returned arrays belong to
    the caller. Drain in batches to bound caller memory.
    """

    def __init__(self, voxel: float = 0.03, block: int = 16):
        if not 0.005 <= voxel <= 1 or not isinstance(block, int) or not 1 <= block <= 64:
            raise ValueError("invalid volume dimensions")
        self._lock = threading.Lock()  # ctypes releases the GIL
        self._full = False
        self._lib = _native()
        self._handle = self._lib.create_volume(voxel, block)
        if not self._handle:
            raise MemoryError
        weakref.finalize(self, self._lib.destroy_volume, self._handle)

    def integrate(self, pose, k, depth_mm, weight: float = 1.0, sure=None) -> None:
        """Fuse axial millimetres. Zero is unknown.

        sure is a matching bool grid (True high, False medium). Omitting
        it treats every return as high, including provisional far hits.
        """
        depth = np.asarray(depth_mm)
        h, w = depth.shape
        if depth.dtype != np.uint16 or not (48 <= h <= 192 and 64 <= w <= 256):
            raise ValueError("expected 64x48..256x192 uint16 depth")
        if sure is None:
            sure = np.ones_like(depth, dtype=bool)
        elif (
            not isinstance(sure, np.ndarray) or sure.dtype != np.bool_ or sure.shape != depth.shape
        ):
            raise ValueError("expected a matching boolean confidence grid")
        p = np.asarray(pose, dtype=np.float64)
        lens = np.asarray(k, dtype=np.float64)
        if (
            p.shape != (7,)
            or not np.all(np.abs(p) <= 1e5)
            or lens.shape != (4,)
            or not np.all((lens[:2] >= 0.1) & (lens[:2] <= 100))
            or not np.all((lens[2:] >= 0) & (lens[2:] <= 1))
            or not math.isfinite(weight)
            or weight < 0
        ):
            raise ValueError("invalid camera or weight")
        if weight < np.finfo(np.float32).tiny:
            return
        axes = Rotation.from_quat(p[3:]).as_matrix().T * np.array([[1], [-1], [-1]])
        pixels = (lens * [w, h, w, h]).astype(np.float32)
        camera = np.concatenate((p[:3], axes.ravel(), pixels)).astype(np.float32)
        z, strength = _observations(depth, pixels, sure)
        if not z.any():
            return
        with self._lock:
            status = self._lib.integrate_volume(
                self._handle,
                camera.ctypes.data,
                z.ctypes.data,
                strength.ctypes.data,
                w,
                h,
                min(weight, 8),
            )
            if status < 0:
                raise MemoryError
            if status and not self._full:
                self._full = True
                warnings.warn(
                    "TSDF capacity reached, updating existing bricks only",
                    RuntimeWarning,
                    stacklevel=2,
                )

    def fill(self, data: bytes) -> None:
        """A full v1 phone batch. A serial identifies a slot, never a surface."""
        if len(data) >= 15 * 1024:
            return
        try:
            packet = Packet.decode(data)
        except (ValueError, struct.error):
            return
        if packet.kind not in ("add", "update") or not 0 < len(packet.indices) <= 900:
            return
        xyz = np.asarray(packet.values, dtype=np.float32).reshape(-1, 3)
        if not np.all(np.abs(xyz) <= 2000):
            return
        triangles = xyz[np.asarray(packet.indices)]
        with self._lock:
            status = self._lib.fill_volume(
                self._handle, packet.ms, triangles.ctypes.data, len(triangles) // 3
            )
            if status < 0:
                raise MemoryError

    def dirty(self, limit: int) -> list[Mesh]:
        info = (ct.c_int * 5)()
        vertices = np.empty((343, 3), np.float32)
        triangles = np.empty((1296, 3), np.uint16)
        vp, tp = vertices.ctypes.data, triangles.ctypes.data
        result: list[Mesh] = []
        with self._lock:
            for _ in range(limit):
                status = self._lib.next_mesh(self._handle, info, vp, tp)
                if status < 0:
                    raise MemoryError
                if not status:
                    break
                i, j, k, n, m = info
                result.append(((i, j, k), vertices[:n].copy(), triangles[:m].copy()))
        return result
