"""Quality Fast: a full-resolution Photo layer from an uploaded `.hexcap`, on the CPU.

The live buildup worker (tools/live/buildup) sees only the 640x360 LiveKit preview. The
phone also records the whole scan (4K HEVC, ARKit poses, intrinsics and LiDAR depth) and
uploads it after Stop. This stage reads that archive and writes what the live worker
would have written had it seen the real frames:

* keyframes chosen by the live rule (350 ms, 18 cm or 8 degrees), the sharpest frame of a
  small window around each, as T2KF patches at up to `max_edge` pixels with the
  `SENSOR_MARK` comment (sensor orientation, full-range colour);
* `spz` tiles fitted from the full 256x192 depth with ARKit's confidence, in `cell_m`
  cells (2 cm by default, the live worker uses 4 cm), coloured from the full frame.

No GPU and no training. Everything is in the ARKit session frame; `apps/api` aligns it to
the scan's live keyframes when it publishes (app/worker/photo.py), so this stage needs no
database.

Two decoding rules are load-bearing (see the live worker's `sensor_pixels` fix):

* orientation: the phone writes `rgb.mov` with a 90-degree display matrix, while the
  intrinsics and depth are sensor-space. Frames are decoded with `-noautorotate`, and a
  frame whose size differs from the frame log is refused rather than turned;
* colour: ARKit's `capturedImage` is full-range YCbCr. The decoded planes are converted
  here, with the range the stream declares (`tv` is video range; `pc`, `yuvj*` and an
  untagged stream are full range), never by an implicit swscale conversion.
  HDR is tone mapped to SDR sRGB first.
"""

from __future__ import annotations

import io
import json
import math
import shutil
import struct
import subprocess
import tempfile
import time
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

import capture_bundle as bundle
import fill_depth
import phone_depth
import true_path
import video
from artifacts import ArtifactDecl
from captures_bridge import pack_spz
from contracts import MetricValue, StageContext, StageOutcome
from registry import stage_impl

U8 = npt.NDArray[np.uint8]
F32 = npt.NDArray[np.float32]
F64 = npt.NDArray[np.float64]

SCHEMA = "photo-fullres/1"
ARTIFACT = "photo"
DOCUMENT = "photo.json"
#: Readers (apps/api keyframes.py, the web viewer) skip their old-video corrections for it.
SENSOR_MARK = b"T2KF sensor full-range"
SH_C0 = 0.28209479177387814
#: The API stores a preview of at most 4 MiB of base64 (schemas/scene.py RevisionCreate).
MAX_PREVIEW = 3 * 1024 * 1024
#: The T2KF depth grid limit every reader enforces.
GRID_MAX = (160, 120)
#: Planar 4:2:0 formats this decoder reads byte for byte. Anything else is refused.
PLANAR = {"yuv420p": 1, "yuvj420p": 1, "yuv420p10le": 2}

PHOTO = ArtifactDecl(
    ARTIFACT,
    kind="dir",
    summary="Full-resolution keyframes and depth tiles, ARKit frame, for the Photo layer",
    required_members=(DOCUMENT,),
    stub_members=(DOCUMENT,),
)


@dataclass(frozen=True)
class Settings:
    max_edge: int = 1920
    jpeg_quality: int = 90
    min_gap_s: float = 0.35
    min_move_m: float = 0.18
    min_turn_deg: float = 8.0
    #: Frames either side of a selected frame that compete on sharpness.
    window: int = 2
    cell_m: float = 0.02
    tile_frames: int = 8
    min_confidence: int = 1
    #: `auto` reads the stream's tag. `full` or `video` override it.
    colour_range: str = "auto"
    #: Put the phone's path right from its LiDAR first, as the finished model does.
    true_path: bool = False
    threads: int = 2

    @classmethod
    def from_params(cls, params: Mapping[str, Any]) -> Settings:
        known = {name: params[name] for name in cls.__dataclass_fields__ if name in params}
        settings = cls(**known)
        if settings.colour_range not in ("auto", "full", "video"):
            raise ValueError("colour_range must be auto, full or video")
        if not 64 <= settings.max_edge <= 2048:
            raise ValueError("max_edge must be 64 to 2048 (the API's MAX_EDGE)")
        if settings.cell_m <= 0 or settings.tile_frames < 1 or settings.window < 0:
            raise ValueError("cell_m, tile_frames and window must be positive")
        return settings


# --- colour -------------------------------------------------------------------------


@dataclass(frozen=True)
class Colour:
    full: bool
    bt709: bool
    reason: str


def colour_of(meta: video.VideoMeta, override: str = "auto") -> Colour:
    """The range and matrix to decode with, and why."""
    if meta.is_hdr:
        if video.TONEMAP_NEEDS - video.ffmpeg_filters():
            raise ValueError("HDR requires zscale and tonemap")
        return Colour(False, True, f"{meta.color_transfer} tone mapped to sRGB")
    if meta.color_matrix in ("bt2020nc", "bt2020c") or meta.color_primaries == "bt2020":
        raise ValueError("unsupported BT.2020 stream without HLG or PQ transfer")
    bt709 = meta.color_matrix == "bt709"
    if override != "auto":
        return Colour(override == "full", bt709, f"override {override}")
    if (meta.pixel_format or "").startswith("yuvj"):
        return Colour(True, bt709, "yuvj pixel format")
    if meta.color_range == "tv":
        return Colour(False, bt709, "tagged tv")
    if meta.color_range == "pc":
        return Colour(True, bt709, "tagged pc")
    # ARKit's capturedImage is 420f. Reading it as video range was the live clipping bug.
    return Colour(True, bt709, "untagged, ARKit full range")


def ycbcr_to_rgb(y: F32, cb: F32, cr: F32, colour: Colour) -> U8:
    """Planes at the same size, 8-bit code values, to RGB."""
    kr, kb = (0.2126, 0.0722) if colour.bt709 else (0.299, 0.114)
    kg = 1 - kr - kb
    cb = cb - 128.0
    cr = cr - 128.0
    if not colour.full:
        y = (y - 16.0) * (255.0 / 219.0)
        cb = cb * (255.0 / 224.0)
        cr = cr * (255.0 / 224.0)
    r = y + 2 * (1 - kr) * cr
    b = y + 2 * (1 - kb) * cb
    g = (y - kr * r - kb * b) / kg
    rgb = np.stack((r, g, b), axis=-1)
    return np.clip(np.rint(rgb), 0, 255).astype(np.uint8)


def _resized(plane: F32, size: tuple[int, int]) -> F32:
    if plane.shape[::-1] == size:
        return plane
    shrink = size[0] <= plane.shape[1]
    image = Image.fromarray(plane, mode="F")
    method = Image.Resampling.BOX if shrink else Image.Resampling.BILINEAR
    return np.asarray(image.resize(size, method), dtype=np.float32)


def output_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    scale = min(1.0, max_edge / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


# --- decoding -----------------------------------------------------------------------


@dataclass(frozen=True)
class Planes:
    """One decoded frame, kept as the decoder's samples until it is chosen."""

    index: int
    raw: npt.NDArray[Any]
    width: int
    height: int
    divisor: float

    def _plane(self, start: int, stop: int, shape: tuple[int, int]) -> F32:
        return (self.raw[start:stop].astype(np.float32) / self.divisor).reshape(shape)

    @property
    def y(self) -> F32:
        return self._plane(0, self.width * self.height, (self.height, self.width))

    @property
    def cb(self) -> F32:
        luma = self.width * self.height
        return self._plane(luma, luma * 5 // 4, (self.height // 2, self.width // 2))

    @property
    def cr(self) -> F32:
        luma = self.width * self.height
        return self._plane(luma * 5 // 4, luma * 3 // 2, (self.height // 2, self.width // 2))

    def sharpness(self, longest: int = 960) -> float:
        """Laplacian variance of the luma sampled every few pixels: a rank, not a value."""
        step = max(1, math.ceil(max(self.width, self.height) / longest))
        y = self.raw[: self.width * self.height].reshape(self.height, self.width)
        return video.laplacian_variance(y[::step, ::step].astype(np.float64) / self.divisor)


def decode_argv(
    source: Path, indices: Sequence[int], pixel_format: str, threads: int, *, hdr: bool = False
) -> list[str]:
    """Only the listed frames in sensor orientation.

    `-noautorotate` ignores the display matrix. SDR stays in the decoder's own format so
    no swscale conversion can re-range the samples behind our back.
    """
    expression = "+".join(f"eq(n\\,{i})" for i in indices)
    filters = [f"select='{expression}'"]
    if hdr:
        # Reuse normalize's linear-light Hable curve and BT.709 primaries. The JPEG
        # reader assumes sRGB, so encode that transfer with a limited BT.709 matrix.
        filters.append(video.TONEMAP_FILTER.replace("t=bt709:", "t=iec61966-2-1:"))
    return [
        video.ffmpeg_exe(),
        "-xerror",
        "-filter_threads",
        "1",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(threads),
        "-noautorotate",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-vf",
        ",".join(filters),
        "-threads",
        "1",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        pixel_format,
        "-f",
        "rawvideo",
        "pipe:1",
    ]


def decode(
    source: Path,
    indices: Sequence[int],
    width: int,
    height: int,
    pixel_format: str,
    threads: int = 2,
    *,
    hdr: bool = False,
) -> Iterator[Planes]:
    """The frames `indices` (sorted, unique) as float planes in 8-bit code values."""
    if pixel_format not in PLANAR:
        raise ValueError(f"unsupported pixel format {pixel_format!r}; expected 8/10-bit 4:2:0")
    if width % 2 or height % 2:
        raise ValueError("4:2:0 frames must have even dimensions")
    depth = PLANAR[pixel_format]
    luma = width * height
    chroma = luma // 4
    size = (luma + 2 * chroma) * depth
    dtype = np.dtype("<u2") if depth == 2 else np.dtype(np.uint8)
    divisor = 4.0 if depth == 2 else 1.0
    argv = decode_argv(source, indices, pixel_format, threads, hdr=hdr)
    # A corrupt stream can fill an unread stderr pipe and stall the whole worker.
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(  # noqa: S603
            argv, stdout=subprocess.PIPE, stderr=errors
        ) as process,
    ):
        assert process.stdout is not None
        produced = 0
        for index in indices:
            data = process.stdout.read(size)
            if len(data) != size:
                break
            produced += 1
            yield Planes(index, np.frombuffer(data, dtype=dtype), width, height, divisor)
        process.stdout.close()
        code = process.wait()
        errors.seek(max(0, errors.tell() - 1024))
        stderr = errors.read().decode(errors="replace")
    if code or produced != len(indices):
        raise ValueError(
            f"decoded {produced} of {len(indices)} selected frames at {width}x{height} "
            f"(ffmpeg exit {code}): {stderr.strip()[-400:]}"
        )


# --- geometry -----------------------------------------------------------------------


def rigid(transform: F64) -> tuple[F64, F64]:
    """Camera-to-world rotation (nearest proper rotation) and centre, ARKit axes."""
    u, _, vt = np.linalg.svd(transform[:3, :3])
    if np.linalg.det(u @ vt) < 0:
        u[:, -1] *= -1
    return u @ vt, transform[:3, 3].astype(np.float64)


def quat_xyzw(rotation: F64) -> list[float]:
    w, x, y, z = bundle.quaternion(rotation)
    q = np.array([x, y, z, w], dtype=np.float64)
    q /= np.linalg.norm(q)
    if q[3] < 0:
        q = -q
    return [float(v) for v in q]


def pose7(transform: F64) -> list[float]:
    rotation, centre = rigid(transform)
    return [*(float(v) for v in centre), *quat_xyzw(rotation)]


def normalized_k(frame: Mapping[str, Any]) -> tuple[float, float, float, float]:
    k = bundle.matrix(frame["intrinsics"], 3)
    w, h = frame["imageWidth"], frame["imageHeight"]
    return (float(k[0, 0] / w), float(k[1, 1] / h), float(k[0, 2] / w), float(k[1, 2] / h))


def angle_deg(a: F64, b: F64) -> float:
    cosine = (float(np.trace(a.T @ b)) - 1) / 2
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def windows(frames: Sequence[Mapping[str, Any]], settings: Settings) -> list[list[int]]:
    """Live keyframe spacing, then a few neighbours each to pick the sharpest from.

    Only normally tracked frames that carry depth. Windows never overlap.
    """
    usable = [
        f for f in frames if f.get("trackingState") == "normal" and isinstance(f.get("depth"), dict)
    ]
    accepted: list[tuple[F64, F64]] = []
    chosen: list[list[int]] = []
    last = -math.inf
    end = -1
    for position, frame in enumerate(usable):
        t = float(frame["timestamp"])
        if t - last < settings.min_gap_s:
            continue
        rotation, centre = rigid(bundle.matrix(frame["transform"], 4))
        if any(
            np.linalg.norm(c - centre) < settings.min_move_m
            and angle_deg(r, rotation) < settings.min_turn_deg
            for r, c in accepted
        ):
            continue
        accepted.append((rotation, centre))
        last = t
        low = max(position - settings.window, end + 1)
        high = min(position + settings.window, len(usable) - 1)
        window = [int(usable[i]["index"]) for i in range(low, high + 1)]
        chosen.append(window)
        end = high
    return chosen


# --- depth, patches and tiles -------------------------------------------------------


def read_depth(directory: Path, ref: Mapping[str, Any]) -> tuple[F32, U8]:
    w, h = int(ref["width"]), int(ref["height"])
    if not (1 <= w <= 256 and 1 <= h <= 192):
        raise ValueError("depth exceeds the phone's 256x192 grid")
    path = directory / bundle.safe_name(ref["file"])
    mask = directory / bundle.safe_name(ref["confidence"])
    z = phone_depth.metres(path, w, h)
    c = np.frombuffer(phone_depth.plane(mask, w, h, confidence=True), dtype=np.uint8)
    return z, c.reshape(h, w)


def valid_depth(z: F32, confidence: U8, minimum: int) -> npt.NDArray[np.bool_]:
    with np.errstate(invalid="ignore"):
        return np.isfinite(z) & (z >= 0.15) & (z <= 10) & (confidence >= minimum)


def depth_grid(z: F32, valid: npt.NDArray[np.bool_]) -> npt.NDArray[np.uint16]:
    """Millimetres on a grid within `GRID_MAX`, by whole blocks that agree.

    A block is kept only when every ray in it is valid and they lie within 4 % of each
    other, so a grid cell never spans a depth edge (the viewer drops spanning faces too).
    """
    h, w = z.shape
    f = max(1, math.ceil(w / GRID_MAX[0]), math.ceil(h / GRID_MAX[1]))
    gh, gw = h // f, w // f
    blocks = np.where(valid, z, np.nan)[: gh * f, : gw * f].reshape(gh, f, gw, f)
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        low = np.nanmin(blocks, axis=(1, 3))
        high = np.nanmax(blocks, axis=(1, 3))
        mean = np.nanmean(blocks, axis=(1, 3))
    whole = valid[: gh * f, : gw * f].reshape(gh, f, gw, f).all(axis=(1, 3))
    keep = whole & (high - low < 0.04 * low)
    return np.where(keep, np.rint(mean * 1000), 0).astype(np.uint16)


def mark(jpeg: bytes) -> bytes:
    segment = b"\xff\xfe" + struct.pack(">H", len(SENSOR_MARK) + 2) + SENSOR_MARK
    return jpeg[:2] + segment + jpeg[2:]


def patch(rgb: U8, grid: npt.NDArray[np.uint16], k: Sequence[float], quality: int) -> bytes:
    gh, gw = grid.shape
    header = struct.pack("<4sHH4f", b"T2KF", gw, gh, *k)
    buffer = _jpeg(rgb, quality)
    return header + grid.astype("<u2").tobytes() + mark(buffer)


def _jpeg(rgb: U8, quality: int) -> bytes:
    out = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()


def samples(
    z: F32,
    valid: npt.NDArray[np.bool_],
    confidence: U8,
    rgb: U8,
    k: Sequence[float],
    transform: F64,
) -> F32:
    """Rows of x, y, z, r, g, b, footprint, confidence in the ARKit world frame."""
    h, w = z.shape
    small = np.asarray(
        Image.fromarray(rgb, mode="RGB").resize((w, h), Image.Resampling.BOX), dtype=np.float32
    )
    y, x = np.nonzero(valid)
    d = z[y, x].astype(np.float64)
    fx, fy, cx, cy = k
    u, v = (x + 0.5) / w, (y + 0.5) / h
    local = np.column_stack(((u - cx) * d / fx, (cy - v) * d / fy, -d))
    rotation, centre = rigid(transform)
    world = local @ rotation.T + centre
    footprint = d / min(w * fx, h * fy)
    padded = np.pad(np.where(valid, z, 0).astype(np.float64), 1)
    support = sum(
        (np.abs(padded[y + j, x + i] - d) < 2 * footprint).astype(np.float64)
        for i, j in ((1, 0), (0, 1), (1, 2), (2, 1))
    )
    weight = (confidence[y, x] / 2.0) * (1 + support) / 5
    return np.column_stack((world, small[y, x] / 255.0, footprint, weight)).astype(np.float32)


@dataclass(frozen=True)
class Cloud:
    means: F64
    rgb: F64
    scales: F64
    opacity: F64

    def spz(self) -> bytes:
        return pack_spz(
            self.means,
            (np.clip(self.rgb, 0, 1) - 0.5) / SH_C0,
            np.log(self.opacity / (1 - self.opacity)),
            np.log(self.scales),
            np.tile([0.0, 0.0, 0.0, 1.0], (len(self.means), 1)),
        )


def fit(rows: F32, cell: float) -> Cloud:
    """The live worker's two robust sweeps (buildup.geometry.fit) in `cell` cells."""
    data = rows.astype(np.float64)
    _, ids = np.unique(np.floor(data[:, :3] / cell), axis=0, return_inverse=True)
    ids = ids.reshape(-1)
    weight = data[:, 7]
    estimate = data
    for _ in range(2):
        total = np.bincount(ids, weight)
        estimate = np.column_stack([np.bincount(ids, weight * col) / total for col in data.T])
        residual = data[:, :6] - estimate[ids, :6]
        error = ((residual / [0.02, 0.02, 0.02, 0.12, 0.12, 0.12]) ** 2).sum(axis=1)
        weight = data[:, 7] / (1 + error)
    size = np.clip(0.58 * np.maximum(estimate[:, 6:7], cell), 0.004, 0.08)
    return Cloud(
        estimate[:, :3],
        estimate[:, 3:6],
        np.repeat(size, 3, axis=1),
        np.clip(0.22 + 0.7 * estimate[:, 7], 0.05, 0.95),
    )


def bounds(points: F64 | F32) -> list[float]:
    return [float(v) for v in (*points.min(axis=0), *points.max(axis=0))]


# --- the build ----------------------------------------------------------------------


@dataclass
class _Kept:
    index: int
    rows: F32


def _luma_stats(y: F32) -> tuple[float, float, float]:
    sample = y[::4, ::4]
    return (
        float(sample.mean()),
        float((sample < 16).mean()),
        float((sample > 235).mean()),
    )


def put_right(
    capture: bundle.Bundle, picks: Sequence[Sequence[int]]
) -> tuple[Sequence[Mapping[str, Any]], dict[str, Any]]:
    """The frame log on its LiDAR-corrected path (true_path.py), and the report."""
    middle = {window[len(window) // 2] for window in picks}
    rows = [dict(f) for f in capture.frames if int(f["index"]) in middle]
    names = [f"{int(f['index']):06d}" for f in rows]
    changes, report = true_path.find(
        rows, fill_depth.kept_lidar(capture.directory, rows, names), names
    )
    return true_path.carry(capture.frames, changes), report


def build(
    capture: bundle.Bundle,
    out: Path,
    settings: Settings,
    log: Callable[[str], None] = lambda _: None,
) -> dict[str, MetricValue]:
    """Write `photo.json` and its blobs into `out`. Returns the stage metrics."""
    began = time.monotonic()
    source = capture.directory / "rgb.mov"
    frames = capture.frames
    first = frames[0]
    width, height = int(first["imageWidth"]), int(first["imageHeight"])
    meta = video.probe(source)
    if (meta.width, meta.height) != (width, height):
        # The container's coded size, before any display matrix. A mismatch is a bundle
        # problem, never something to fix by turning pixels.
        raise ValueError(
            f"rgb.mov is {meta.width}x{meta.height}, the frame log says {width}x{height}"
        )
    if width * height > 3840 * 2160 or meta.pixel_format not in PLANAR:
        raise ValueError("expected a phone recording up to 4K in planar 4:2:0")
    pixel_format = "yuv420p" if meta.is_hdr else meta.pixel_format
    colour = colour_of(meta, settings.colour_range)
    log(
        f"fullres: {len(frames)} frames {width}x{height} {pixel_format} "
        f"range={meta.color_range} matrix={meta.color_matrix} rotation={meta.rotation_deg} "
        f"-> full={colour.full} bt709={colour.bt709} ({colour.reason})"
    )
    picks = windows(frames, settings)
    if not picks:
        raise ValueError("no tracked frames with usable depth")
    # Keyframes and tiles stand where the finished model puts them; the trajectory stays the
    # phone's own, because the live frames it is matched with by time carry that one.
    placed, path = put_right(capture, picks) if settings.true_path else (frames, None)
    by_index = {int(f["index"]): f for f in placed}
    if path:
        log("true path: " + json.dumps(path))
    wanted = sorted({i for window in picks for i in window})
    owner = {i: n for n, window in enumerate(picks) for i in window}
    best: dict[int, tuple[float, Planes]] = {}
    size = output_size(width, height, settings.max_edge)
    kept: list[dict[str, Any]] = []
    pending: list[_Kept] = []
    decode_began = time.monotonic()
    luma: list[tuple[float, float, float]] = []
    clipped: list[float] = []
    means: list[F64] = []

    tiles: list[dict[str, Any]] = []
    splats = 0
    fit_s = 0.0

    def emit(group: list[_Kept]) -> None:
        nonlocal splats
        cloud = fit(np.concatenate([g.rows for g in group]), settings.cell_m)
        blob = cloud.spz()
        if len(blob) > MAX_PREVIEW and len(group) > 1:
            half = len(group) // 2
            emit(group[:half])
            emit(group[half:])
            return
        if len(blob) > MAX_PREVIEW:
            raise ValueError(f"tile at frame {group[0].index} is past the preview cap")
        name = f"tile_{group[0].index:06d}.spz"
        (out / name).write_bytes(blob)
        splats += len(cloud.means)
        tiles.append(
            {
                "first": group[0].index,
                "frames": [g.index for g in group],
                "bounds": bounds(cloud.means),
                "count": len(cloud.means),
                "file": name,
                "bytes": len(blob),
            }
        )

    def flush_tile() -> None:
        nonlocal fit_s
        began = time.monotonic()
        emit(pending)
        pending.clear()
        fit_s += time.monotonic() - began

    def finish(window: int) -> None:
        score, planes = best.pop(window)
        frame = by_index[planes.index]
        full_y = planes.y
        y = _resized(full_y, size)
        rgb = ycbcr_to_rgb(y, _resized(planes.cb, size), _resized(planes.cr, size), colour)
        luma.append(_luma_stats(full_y))
        clipped.append(float((rgb == 255).any(axis=2).mean()))
        means.append(rgb.reshape(-1, 3).mean(axis=0))
        z, confidence = read_depth(capture.directory, frame["depth"])
        valid = valid_depth(z, confidence, settings.min_confidence)
        k = normalized_k(frame)
        transform = bundle.matrix(frame["transform"], 4)
        rows = samples(z, valid, confidence, rgb, k, transform)
        grid = depth_grid(z, valid)
        if not grid.any():
            return
        name = f"kf_{planes.index:06d}.t2kf"
        blob = patch(rgb, grid, k, settings.jpeg_quality)
        if len(blob) > MAX_PREVIEW:
            raise ValueError(f"keyframe {planes.index} is {len(blob)} bytes, past the preview cap")
        (out / name).write_bytes(blob)
        kept.append(
            {
                "index": planes.index,
                "t": float(frame["timestamp"]),
                "pose": pose7(transform),
                "k": list(k),
                "width": size[0],
                "height": size[1],
                "bounds": bounds(rows[:, :3]),
                "sharpness": round(score, 3),
                "file": name,
                "bytes": len(blob),
            },
        )
        pending.append(_Kept(planes.index, rows))
        if len(pending) == settings.tile_frames:
            flush_tile()

    decoded = 0
    for planes in decode(
        source, wanted, width, height, pixel_format, settings.threads, hdr=meta.is_hdr
    ):
        decoded += 1
        window = owner[planes.index]
        score = planes.sharpness()
        if window not in best or score > best[window][0]:
            best[window] = (score, planes)
        if planes.index == picks[window][-1]:
            finish(window)
    for window in sorted(best):
        finish(window)
    if pending:
        flush_tile()
    if not kept:
        raise ValueError("no keyframes with usable depth")
    decode_s = time.monotonic() - decode_began - fit_s

    # Index, seconds from the first frame, ARKit pose: what the API aligns with.
    trajectory = [
        [int(f["index"]), float(f["timestamp"]), *pose7(bundle.matrix(f["transform"], 4))]
        for f in frames
        if f.get("trackingState") == "normal"
    ]
    rgb_mean = np.mean(means, axis=0) if means else np.zeros(3)
    stats: dict[str, MetricValue] = {
        "frames": len(frames),
        "windows": len(picks),
        "decodedFrames": decoded,
        "keyframes": len(kept),
        "tiles": len(tiles),
        "splats": splats,
        "inputWidth": width,
        "inputHeight": height,
        "outputWidth": size[0],
        "outputHeight": size[1],
        "pixelFormat": meta.pixel_format,
        "colourFull": colour.full,
        "colourBt709": colour.bt709,
        "colourReason": colour.reason,
        "decodeMsPerFrame": round(1000 * decode_s / max(decoded, 1), 1),
        "msPerKeyframe": round(1000 * (decode_s + fit_s) / max(len(kept), 1), 1),
        "decodeS": round(decode_s, 2),
        "fitS": round(fit_s, 2),
        "lumaMean": round(float(np.mean([s[0] for s in luma])) if luma else 0.0, 2),
        "lumaBelow16": round(float(np.mean([s[1] for s in luma])) if luma else 0.0, 5),
        "lumaAbove235": round(float(np.mean([s[2] for s in luma])) if luma else 0.0, 5),
        "rgbClipped255": round(float(np.mean(clipped)) if clipped else 0.0, 5),
        "rgbMeanR": round(float(rgb_mean[0]), 2),
        "rgbMeanG": round(float(rgb_mean[1]), 2),
        "rgbMeanB": round(float(rgb_mean[2]), 2),
        "totalS": round(time.monotonic() - began, 2),
    }
    document = {
        "schema": SCHEMA,
        "startedAt": capture.manifest["startedAt"],
        "source": {
            "width": width,
            "height": height,
            "pixelFormat": meta.pixel_format,
            "colorRange": meta.color_range,
            "colorMatrix": meta.color_matrix,
            "colorTransfer": meta.color_transfer,
            "rotationDeg": meta.rotation_deg,
        },
        "decode": {"full": colour.full, "bt709": colour.bt709, "reason": colour.reason},
        "cellM": settings.cell_m,
        "trajectory": trajectory,
        "truePath": path,
        "keyframes": kept,
        "tiles": tiles,
        "stats": stats,
    }
    (out / DOCUMENT).write_text(json.dumps(document) + "\n")
    log("fullres: " + json.dumps(stats))
    return stats


@stage_impl(
    "fullres_photo",
    consumes=("upload",),
    produces=(PHOTO,),
    summary="Quality Fast: full-resolution Photo keyframes and depth tiles, CPU only",
)
def fullres_photo(ctx: StageContext) -> StageOutcome:
    """Real: the bundle's video, poses and depth become the Photo layer's elements."""
    archive, segments = bundle.bundle_input(ctx.input("upload"))
    directory = ctx.work_dir / "capture-bundle"
    if directory.exists():
        shutil.rmtree(directory)
    capture = bundle.unpack(archive, directory, segments)
    if not capture.manifest.get("video"):
        raise ValueError("this capture has no video stream")
    out = ctx.output(ARTIFACT)
    for stale in out.iterdir():
        stale.unlink()
    try:
        metrics = build(capture, out, Settings.from_params(ctx.params), ctx.log)
    finally:
        # The archive is still in the upload; the unpacked copy is only disk.
        shutil.rmtree(directory, ignore_errors=True)
    return StageOutcome(
        metrics=metrics,
        summary=(
            f"{metrics['keyframes']} keyframes at {metrics['outputWidth']}x"
            f"{metrics['outputHeight']}, {metrics['tiles']} tiles"
        ),
    )
