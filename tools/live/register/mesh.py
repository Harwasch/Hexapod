"""CPU rasterizer for a baseline triangle mesh with per-corner texture coordinates."""

import ctypes as ct
import functools
import subprocess
import tempfile
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

# A cancelled asyncio.to_thread call cannot kill its thread. Poll between
# bounded batches of native work, including unusually large projected faces.
Stop = ct.CFUNCTYPE(ct.c_bool)
stopped: ContextVar[Callable[[], bool]] = ContextVar("stopped", default=lambda: False)


def checkpoint() -> None:
    if stopped.get()():
        raise TimeoutError


def axes(pose: np.ndarray) -> np.ndarray:
    """Camera to scene, mapping OpenCV +Y down, +Z forward to the room convention."""
    return Rotation.from_quat(pose[3:]).as_matrix() * [1, -1, -1]


@dataclass
class Mesh:
    triangles: np.ndarray  # N x 3 x 3, metres
    uv: np.ndarray  # N x 3 x 2, texture pixel centres
    texture: np.ndarray  # RGB8

    @classmethod
    def load(cls, path: Path) -> "Mesh":
        with np.load(path, allow_pickle=False) as data:
            return cls(data["triangles"], data["uv"], data["texture"])

    def render(
        self, pose: np.ndarray, k: np.ndarray, size: tuple[int, int]
    ) -> tuple[np.ndarray, np.ndarray]:
        depth, tex = self._project(pose, k, size, True)
        assert tex is not None
        return cv2.remap(self.texture, tex, None, cv2.INTER_LINEAR, borderValue=(32, 42, 58)), depth

    def depth(
        self,
        pose: np.ndarray,
        k: np.ndarray,
        size: tuple[int, int],
        measured: np.ndarray | None = None,
    ) -> np.ndarray:
        return self._project(pose, k, size, False, measured)[0]

    def _project(
        self,
        pose: np.ndarray,
        k: np.ndarray,
        size: tuple[int, int],
        color: bool,
        measured: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray | None]:
        w, h = size
        t = self.triangles
        if (
            not all(isinstance(d, (int, np.integer)) and 0 < d < 32767 for d in size)
            or int(w) * int(h) > 64_000_000
            or t.ndim != 3
            or t.shape[1:] != (3, 3)
            or self.uv.shape != (len(t), 3, 2)
            or np.shape(pose) != (7,)
            or np.shape(k) != (3, 3)
            or not np.array_equal(k[2], [0, 0, 1])
        ):
            raise ValueError("invalid mesh or projection")
        # Keep double precision for unquantized inputs. No per-view mesh copies for GLBs.
        xyz = np.require(t, np.float32 if t.dtype == np.float32 else np.float64, ["C", "A"])
        uv = np.require(self.uv, np.float64, ["C", "A"]) if color else None
        projection = np.ascontiguousarray(np.asarray(k, dtype=float) @ axes(pose).T)
        origin = np.require(pose, np.float64, ["C", "A"])
        depth = np.zeros((h, w), np.float32)
        tex = np.full((h, w, 2), -1, np.float32) if color else None
        holes = None
        if measured is not None:
            if measured.shape != (h, w):
                raise ValueError("invalid depth grid")
            # For each x, jump to the first missing sample at or after x.
            # A sentinel column terminates each row, even at the right edge.
            holes = np.full((h, int(w) + 1), w, np.int16)
            np.copyto(holes[:, :-1], np.arange(w, dtype=np.int16), where=measured <= 0)
            reverse = holes[:, ::-1]
            np.minimum.accumulate(reverse, axis=1, out=reverse)
        native().raster(
            xyz.ctypes.data,
            xyz.itemsize,
            len(t),
            None if uv is None else uv.ctypes.data,
            projection.ctypes.data,
            origin.ctypes.data,
            w,
            h,
            depth.ctypes.data,
            None if tex is None else tex.ctypes.data,
            None if holes is None else holes.ctypes.data,
            Stop(stopped.get()),
        )
        checkpoint()
        np.divide(1, depth, out=depth, where=depth > 0)
        return depth, tex


@functools.cache
def native() -> ct.CDLL:
    path = Path(__file__).with_name("_mesh.so")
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
    lib.raster.argtypes = [
        ptr,
        ct.c_int,
        ct.c_size_t,
        ptr,
        ptr,
        ptr,
        ct.c_int,
        ct.c_int,
        ptr,
        ptr,
        ptr,
        Stop,
    ]
    lib.raster.restype = None
    lib.splat.argtypes = [
        ct.c_int,
        ct.c_int,
        ptr,
        ptr,
        ptr,
        ptr,
        ct.c_float,
        ptr,
        ptr,
        Stop,
    ]
    lib.splat.restype = None
    return lib


def raster_batch(
    p: np.ndarray,
    uv: np.ndarray,
    size: tuple[int, int],
    lo: np.ndarray,
    span: np.ndarray,
    valid: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Perspective-correct rasterization over the selected triangle bounding boxes."""
    w, h = size
    width, height = span[valid].T
    count = width * height
    ids = np.repeat(np.flatnonzero(valid), count)
    offset = np.arange(len(ids)) - np.repeat(count.cumsum() - count, count)
    x = lo[ids, 0] + offset % span[ids, 0]
    y = lo[ids, 1] + offset // span[ids, 0]
    coeff = np.linalg.inv(p[valid])
    rays = np.column_stack([x, y, np.ones(len(x))])
    weights = np.einsum("ij,ijk->ik", rays, np.repeat(coeff, count, axis=0))
    mask = (weights >= 0).all(1)
    weights = weights[mask]
    ix = y[mask] * w + x[mask]
    inv = weights.sum(1)
    z = np.zeros(w * h)
    np.maximum.at(z, ix, inv)
    front = inv == z[ix]
    tex = np.full((w * h, 2), -1, np.float32)
    tex[ix[front]] = (
        np.einsum("ij,ijk->ik", weights[front], uv[ids[mask][front]]) / inv[front, None]
    )
    return z, tex
