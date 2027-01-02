"""Fill the holes in OpenMVS depth maps with the phone's own LiDAR, before fusion.

Photo depth has no answer on plain walls, glare and thin overlap; those become holes the
surface step then bridges with guesses. The phone measured most of them. This step runs
between `DensifyPointCloud --fusion-mode 1` (depth maps only) and the fusing run:

- a pixel that already has photo depth is never touched;
- a hole takes the LiDAR depth of the same frame, sampled through that frame's own lens,
  only where the phone was sure of it (highest confidence), near enough for the sensor
  and away from depth edges, where a 256x192 raster smears foreground into background;
- each frame's LiDAR is first scaled to its photo depth (the pose stage may have moved
  the scale a little); a frame whose scale is more than `MAX_SCALE` off is left alone when
  the scan's own scale was not measured (`true_scale.py`), as is a frame with too little
  overlap when no scan-wide scale is known.

When the scan's scale was measured, a frame that far from it has bad photo depth, not bad
LiDAR: with too little movement between photos, depth comes out near and wavy. That frame
takes the LiDAR wherever it is trusted, and the rest of its photo depth is rescaled.

Filled pixels carry a low confidence, so photo depth outweighs them wherever they fuse,
and fusion still requires several frames to agree before it keeps a point.

`lidar.npz` (the `phone_frames` stage) holds one entry pair per kept frame, by frame file
stem: `<stem>.depth` float16 metres and `<stem>.confidence` uint8 (ARKit 0-2).
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import capture_bundle
import phone_depth
import sfm

F32 = npt.NDArray[np.float32]
F64 = npt.NDArray[np.float64]
Bool = npt.NDArray[np.bool_]

LIDAR = "lidar.npz"
#: ARKit's scene depth is specified to about 5 m; closer than 15 cm it reads noise.
NEAR_M, FAR_M = 0.15, 5.0
CONFIDENT = 2
#: A LiDAR pixel whose 3x3 neighbourhood spans more than this share of its depth is on an
#: edge: at 2 m, 6 cm.
EDGE = 0.03
#: Pixels with both depths before a frame's own scale is believed.
MIN_OVERLAP = 500
#: The most a frame's scale may differ from the scan's.
MAX_SCALE = 0.05
#: OpenMVS confidence of a filled pixel. Its fusion weight is 1 / (1 - confidence), so
#: photo depth at 0.9 counts nine times as much.
CONFIDENCE = 0.1

#: LiDAR frames between the kept photos: how close together, how many, and how far in time
#: from a kept one, whose solved camera they follow.
BETWEEN_S, BETWEEN_MAX, BETWEEN_REACH_S = 0.1, 1200, 2.0

_HEADER = struct.Struct("<2sBBIIIIff")
_DEPTH, _NORMAL, _CONFIDENCE, _VIEWS = 1, 2, 4, 8


@dataclass
class DepthMap:
    """One OpenMVS `.dmap` (libs/MVS/Interface.h `HeaderDepthDataRaw`, v2.3.0)."""

    flags: int
    padding: int
    image_size: tuple[int, int]
    image: bytes
    ids: bytes
    k: F64
    pose: bytes
    depth: F32
    normal: F32 | None
    confidence: F32 | None
    views: bytes

    @property
    def name(self) -> str:
        return Path(self.image.decode()).name


def read_dmap(path: Path) -> DepthMap:
    data = path.read_bytes()
    magic, flags, padding, iw, ih, width, height, _, _ = _HEADER.unpack_from(data)
    if magic != b"DR" or not flags & _DEPTH or not width or not height:
        raise ValueError(f"{path.name} is not an OpenMVS depth map")
    at = _HEADER.size

    def take(size: int) -> bytes:
        nonlocal at
        at += size
        if at > len(data):
            raise ValueError(f"{path.name} is truncated")
        return data[at - size : at]

    def plane(*shape: int) -> F32:
        count = int(np.prod(shape))
        return np.frombuffer(take(4 * count), "<f4").reshape(shape).copy()

    image = take(*struct.unpack("<H", take(2)))
    ids = take(4 * struct.unpack("<I", take(4))[0])
    k = np.frombuffer(take(72), "<f8").reshape(3, 3)
    pose = take(96)
    depth = plane(height, width)
    normal = plane(height, width, 3) if flags & _NORMAL else None
    confidence = plane(height, width) if flags & _CONFIDENCE else None
    views = take(4 * width * height) if flags & _VIEWS else b""
    return DepthMap(flags, padding, (iw, ih), image, ids, k, pose, depth, normal, confidence, views)


def write_dmap(path: Path, dmap: DepthMap) -> None:
    valid = dmap.depth[dmap.depth > 0]
    low, high = (float(valid.min()), float(valid.max())) if valid.size else (0.0, 0.0)
    height, width = dmap.depth.shape
    parts = [
        _HEADER.pack(b"DR", dmap.flags, dmap.padding, *dmap.image_size, width, height, low, high),
        struct.pack("<H", len(dmap.image)),
        dmap.image,
        struct.pack("<I", len(dmap.ids) // 4),
        dmap.ids,
        dmap.k.astype("<f8").tobytes(),
        dmap.pose,
        dmap.depth.astype("<f4").tobytes(),
    ]
    parts += [p.astype("<f4").tobytes() for p in (dmap.normal, dmap.confidence) if p is not None]
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(b"".join([*parts, dmap.views]))
    temporary.replace(path)


def _between(rows: list[dict[str, Any]], names: list[str], log: list[dict[str, Any]]) -> Any:
    """Recorded frames whose photo was not kept: (row, stem of the nearest kept frame, the
    move from that camera to this one by the phone's own tracking)."""
    kept = {
        row["depth"]["file"]: Path(name).stem
        for name, row in zip(names, rows, strict=True)
        if isinstance(row.get("depth"), dict)
    }
    usable = [row for row in log if isinstance(row.get("depth"), dict)]
    anchors = [row for row in usable if row["depth"]["file"] in kept]
    if not anchors:
        return
    times = np.array([row["timestamp"] for row in anchors])
    others = [row for row in usable if row["depth"]["file"] not in kept]
    last = -np.inf
    chosen = []
    for row in others:
        if row["timestamp"] - last >= BETWEEN_S:
            last = row["timestamp"]
            chosen.append(row)
    for row in chosen[:: max(1, -(-len(chosen) // BETWEEN_MAX))]:
        gap = np.abs(times - row["timestamp"])
        anchor = anchors[int(gap.argmin())]
        if gap.min() > BETWEEN_REACH_S:
            continue
        r0, t0 = capture_bundle.world_to_camera(capture_bundle.matrix(anchor["transform"], 4))
        r1, t1 = capture_bundle.world_to_camera(capture_bundle.matrix(row["transform"], 4))
        turn = r1 @ r0.T
        move = np.column_stack([turn, t1 - turn @ t0])
        yield row, kept[anchor["depth"]["file"]], move


def _planes(
    directory: Path, reference: dict[str, Any]
) -> tuple[npt.NDArray[np.float16], npt.NDArray[np.uint8]]:
    """A frame's depth (m, 0 where there is none) and confidence, from the unpacked bundle."""
    width, height = int(reference["width"]), int(reference["height"])
    depth = phone_depth.metres(directory / reference["file"], width, height)
    raw = phone_depth.plane(directory / reference["confidence"], width, height, confidence=True)
    return (
        np.nan_to_num(depth, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float16),
        np.frombuffer(raw, np.uint8).reshape(height, width),
    )


def kept_lidar(
    directory: Path, rows: list[dict[str, Any]], names: list[str]
) -> dict[str, npt.NDArray[Any]]:
    """What `save_lidar` writes for the kept frames alone."""
    planes: dict[str, npt.NDArray[Any]] = {}
    for name, row in zip(names, rows, strict=True):
        if isinstance(row.get("depth"), dict):
            stem = Path(name).stem
            planes[f"{stem}.depth"], planes[f"{stem}.confidence"] = _planes(directory, row["depth"])
    return planes


def save_lidar(
    directory: Path,
    rows: list[dict[str, Any]],
    names: list[str],
    out: Path,
    log: list[dict[str, Any]] | None = None,
) -> int:
    """`out`: the LiDAR of each kept frame, from the unpacked bundle. Returns how many.

    With `log`, every recorded frame, also those in between: `~<n>.depth`, `.confidence`,
    `.near` (the kept frame it hangs on) and `.move` (3x4, that camera to this one).
    """
    planes: dict[str, npt.NDArray[Any]] = {}
    wanted = [(row, Path(name).stem) for name, row in zip(names, rows, strict=True)]
    count = 0
    for n, (row, near, move) in enumerate(_between(rows, names, log) if log else ()):
        wanted.append((row, f"~{n}"))
        planes[f"~{n}.near"], planes[f"~{n}.move"] = np.array(near), move
    for row, stem in wanted:
        reference = row.get("depth")
        if not isinstance(reference, dict):
            continue
        count += not stem.startswith("~")
        planes[f"{stem}.depth"], planes[f"{stem}.confidence"] = _planes(directory, reference)
    with out.open("wb") as handle:
        np.savez_compressed(handle, **planes)  # type: ignore[arg-type]
    return count


def _distort(camera: sfm.Camera, x: F64, y: F64) -> tuple[F64, F64]:
    """Pixels of the original photo that see the camera-space rays (x, y, 1)."""
    p = dict(zip(camera.param_names, camera.params, strict=True))
    fx, fy = p.get("fx", p.get("f", 0.0)), p.get("fy", p.get("f", 0.0))
    r2 = x * x + y * y
    radial = 1 + p.get("k1", p.get("k", 0.0)) * r2 + p.get("k2", 0.0) * r2 * r2
    p1, p2 = p.get("p1", 0.0), p.get("p2", 0.0)
    u = x * radial + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
    v = y * radial + 2 * p2 * x * y + p1 * (r2 + 2 * y * y)
    return fx * u + p["cx"], fy * v + p["cy"]


def _window(values: F32, reduce: Any) -> F32:
    padded = np.pad(values, 1, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, (3, 3))
    return np.asarray(reduce(windows, axis=(2, 3)), np.float32)


def trusted(depth: F32, confidence: npt.NDArray[np.uint8], reach: float = FAR_M) -> Bool:
    """LiDAR pixels sure enough, in range and off depth edges."""
    sure = (confidence >= CONFIDENT) & (depth >= NEAR_M) & (depth <= reach)
    spread = _window(depth, np.max) - _window(depth, np.min)
    return np.asarray(sure & (spread <= EDGE * depth))


def sample(
    dmap: DepthMap,
    camera: sfm.Camera,
    depth: F32,
    confidence: npt.NDArray[np.uint8],
    reach: float = FAR_M,
) -> tuple[F32, F32]:
    """The LiDAR as this depth map sees it: depth (0 where not trusted) and unit normals."""
    rows, cols = dmap.depth.shape
    lidar_h, lidar_w = depth.shape
    # OpenMVS scales cameras about pixel centres.
    sx, sy = dmap.image_size[0] / cols, dmap.image_size[1] / rows
    px, py = np.meshgrid(np.arange(cols, dtype=np.float64), np.arange(rows, dtype=np.float64))
    x = ((px + 0.5) * sx - 0.5 - dmap.k[0, 2]) / dmap.k[0, 0]
    y = ((py + 0.5) * sy - 0.5 - dmap.k[1, 2]) / dmap.k[1, 1]
    # COLMAP's pixel (0, 0) corner is at 0, so image size maps linearly onto the raster.
    u, v = _distort(camera, x, y)
    u = u * lidar_w / camera.width - 0.5
    v = v * lidar_h / camera.height - 0.5
    inside = (u >= 0) & (v >= 0) & (u <= lidar_w - 1) & (v <= lidar_h - 1)
    u0 = np.clip(np.floor(u), 0, lidar_w - 2).astype(np.int64)
    v0 = np.clip(np.floor(v), 0, lidar_h - 2).astype(np.int64)
    fu, fv = np.clip(u - u0, 0, 1), np.clip(v - v0, 0, 1)
    good = trusted(depth, confidence, reach)
    out = np.zeros_like(x)
    for dv, du, weight in (
        (0, 0, (1 - fu) * (1 - fv)),
        (0, 1, fu * (1 - fv)),
        (1, 0, (1 - fu) * fv),
        (1, 1, fu * fv),
    ):
        inside &= good[v0 + dv, u0 + du]
        out += weight * depth[v0 + dv, u0 + du]
    out[~inside] = 0
    # Normals from the smoothed raster over two pixels each way: a one-pixel slope at
    # 2 m is mostly sensor noise.
    smooth = _window(_window(depth, np.mean), np.mean)
    near_v = np.clip(np.rint(v), 0, lidar_h - 1).astype(np.int64)
    near_u = np.clip(np.rint(u), 0, lidar_w - 1).astype(np.int64)
    smoothed = smooth[near_v, near_u]
    points = np.dstack([x * smoothed, y * smoothed, smoothed])
    step = max(1, round(2 * cols / lidar_w))
    across = np.roll(points, -step, 1) - np.roll(points, step, 1)
    down = np.roll(points, -step, 0) - np.roll(points, step, 0)
    normal = np.cross(across, down)
    length = np.linalg.norm(normal, axis=2)
    border = np.zeros_like(inside)
    border[step:-step, step:-step] = True
    out[~(border & (length > 0))] = 0
    normal /= np.maximum(length, 1e-12)[..., None]
    # Towards the camera, as OpenMVS stores them.
    away = (normal * np.dstack([x, y, np.ones_like(x)])).sum(2) > 0
    normal[away] *= -1
    return out.astype(np.float32), normal.astype(np.float32)


def _ratio(photo: F32, lidar: F32) -> float | None:
    both = (photo > 0) & (lidar > 0)
    if np.count_nonzero(both) < MIN_OVERLAP:
        return None
    return float(np.median(photo[both] / lidar[both]))


def fill(
    directory: Path,
    poses: Path,
    lidar: Mapping[str, npt.NDArray[Any]],
    measured: float | None = None,
    threads: int = 1,
    scales_used: dict[Path, float] | None = None,
) -> dict[str, float]:
    """Fill every `depth*.dmap` in `directory` in place; what was done, as metrics.

    `measured`: the scan's own size over the LiDAR's, where `true_scale` could tell.
    `scales_used`: save each frame's scale for the longer reach in guess_fill.
    `threads`: frames worked on at once. One at a time took minutes of a build.
    """
    cameras = {c.id: c for c in sfm._read_cameras(poses / "cameras.bin")}
    owner = {i.name: cameras[i.camera_id] for i in sfm._read_images(poses / "images.bin")}
    paths = sorted(p for p in directory.glob("depth*.dmap") if not p.name.endswith(".geo.dmap"))

    def frame(path: Path) -> tuple[DepthMap, F32, F32] | None:
        dmap = read_dmap(path)
        stem = Path(dmap.name).stem
        if dmap.name not in owner or f"{stem}.depth" not in lidar:
            return None
        depth = lidar[f"{stem}.depth"].astype(np.float32)
        return dmap, *sample(dmap, owner[dmap.name], depth, lidar[f"{stem}.confidence"])

    # `lidar` may be a zip file read in place, which two threads cannot share.
    if isinstance(lidar, np.lib.npyio.NpzFile):
        lidar = {key: lidar[key] for key in lidar if not key.startswith("~")}

    def ratio(path: Path) -> float | None:
        seen = frame(path)
        if seen is None:
            return None
        dmap, depth, normal = seen
        # Sampling is the slow part, and too big to keep in memory for a long scan.
        np.save(path.with_suffix(".npy"), np.dstack([depth, normal]))
        return _ratio(dmap.depth, depth)

    def patch(path: Path, scale: float | None) -> tuple[int, int, int, int]:
        """(holes, filled, frames filled, frames replaced) of one depth map."""
        saved = path.with_suffix(".npy")
        if not saved.exists():
            return 0, 0, 0, 0
        planes = np.load(saved)
        saved.unlink()
        dmap, depth, normal = read_dmap(path), planes[..., 0], planes[..., 1:]
        hole = dmap.depth <= 0
        holes = int(hole.sum())
        if scale is None:
            return holes, 0, 0, 0
        take = hole & (depth > 0)
        replaced = 0
        if abs(scale / expected - 1) > MAX_SCALE:
            if measured is None:
                return holes, 0, 0, 0
            take = depth > 0
            dmap.depth *= measured / scale
            scale = measured
            replaced = 1
        if scales_used is not None:
            scales_used[path] = scale
        if not take.any():
            return holes, 0, 0, replaced
        dmap.depth[take] = depth[take] * scale
        if dmap.normal is not None:
            dmap.normal[take] = normal[take]
        if dmap.confidence is not None:
            dmap.confidence[take] = CONFIDENCE
        write_dmap(path, dmap)
        return holes, int((take & hole).sum()), 1, replaced

    expected = 1.0 if measured is None else measured
    with ThreadPoolExecutor(max(1, threads)) as pool:
        found = dict(zip(paths, pool.map(ratio, paths), strict=True))
        ratios = [value for value in found.values() if value is not None]
        common = float(np.median(ratios)) if ratios else None
        fallback = common if measured is None else measured
        scales = [fallback if found[path] is None else found[path] for path in paths]
        done = list(pool.map(patch, paths, scales))
    holes, filled, frames, replaced = (
        sum(column) for column in zip((0, 0, 0, 0), *done, strict=True)
    )
    return {
        "lidarFrames": frames,
        "lidarReplacedFrames": replaced,
        "depthFrames": len(paths),
        "lidarFilledShare": round(filled / holes, 4) if holes else 0.0,
        "lidarScale": round(common, 5) if common is not None else 0.0,
    }
