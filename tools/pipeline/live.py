"""Watching a reconstruction happen: cameras as they are solved, splats as they train.

A capture spends most of its life in two long stages -- the pose solve (minutes on a CPU
box) and training (up to an hour on a GPU) -- and until now a person could only watch a
progress bar. This module is what lets the viewer show the work itself. It has two
halves, one on each side of the stage log:

**In the container**, beside the running tool:

* `MapperWatch` watches the directory COLMAP's incremental mapper writes snapshots into
  (`--Mapper.snapshot_path` / `--Mapper.snapshot_images_freq`, both in COLMAP 3.9.1's
  `colmap mapper -h`), and every `every_s` logs the newest one as a `live-cameras:` line:
  each registered camera's centre, view direction and up, and a sample of the sparse
  points with their colours. Measured on 3.9.1: a snapshot is a directory of
  `cameras.bin`, `images.bin` and `points3D.bin` named after a millisecond timestamp that
  overflows a 32-bit int (`-528822934`), so snapshots are ordered by mtime, never by name;
  and each is **normalised** the way the mapper normalises after a global bundle
  adjustment (centred, extent about 10), so successive snapshots sit roughly on top of one
  another rather than drifting. `emit_model` is the same line for any finished model, so a
  global mapper (GLOMAP) can call it too.
* `SplatWatch` watches gsplat's `ply/` directory for the intermediate splats asked for by
  `--ply_steps` (512d366b retains `point_cloud_<i>.ply` at step `i` for every listed step,
  scaled by `--steps_scaler`, as well as the final one), keeps the `max_gaussians` with
  camera-weighted screen contribution, stratified over space, packs them as SPZ (the
  packer `splat_tiles.py` already uses for the map, which Spark reads) into
  `checkpoint/live/`, and logs a `live-splat:`
  line naming the object key the checkpoint syncer will upload it under. The full
  intermediate PLY is deleted once it is packed: it is hundreds of megabytes and nothing
  else reads it. The final PLY is packed read-only on exit and left for the stage.
  A full run keeps nineteen intermediates plus that final snapshot.
* `emit_seeds` writes the initial SfM and preview-seed points as a bounded binary
  point cloud. Its source codes also let dense initialization call the same writer.

**In the worker**, `latest` reads the newest of each line back out of a stage log, which
is how the supervisor copies them onto the running step (`metrics.live`) for the API.

The records are single JSON objects on one line. Positions are quantised to int16 against an
origin and a scale carried in the line and packed as base64, so the whole cameras line --
400 cameras and 1,500 points at most -- is about 25 kB: small enough for a log line, and
for a row in the database.
"""

from __future__ import annotations

import base64
import contextlib
import itertools
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import sfm
from captures_bridge import SplatFormatError
from live_sample import snapshot_splat

__all__ = [
    "CAMERAS_TAG",
    "LIVE_DIR",
    "MAX_CAMERAS",
    "MAX_GAUSSIANS",
    "MAX_POINTS",
    "SEEDS_TAG",
    "SPLAT_TAG",
    "TRAIN_FRACTIONS",
    "MapperWatch",
    "SplatWatch",
    "decode_cameras",
    "emit_model",
    "emit_seeds",
    "encode_model",
    "latest",
    "parse_line",
    "snapshot_every",
    "snapshot_splat",
    "train_ply_steps",
    "write_seeds",
]

CAMERAS_TAG = "live-cameras: "
SPLAT_TAG = "live-splat: "
TILES_TAG = "live-tiles: "
# Includes interpreter startup. Final packaging has no next-snapshot deadline.
TILES_TIMEOUT_S = 120.0
TRAIN_TAG = "live-train: "
PLAN_TAG = "live-plan: "
MODEL_TAG = "live-model: "
MODEL_PHASES = ("mesh", "texture", "materials", "export")
#: Stage impls that run on the OpenMVS mesh image and report `MODEL_TAG` phases.
MESH_IMPLS = ("textured_mesh", "textured_mesh_lods", "refine_mesh_lods")
SEEDS_TAG = "live-seeds: "
#: The directory under a stage's `checkpoint/` that live snapshots are written into.
LIVE_DIR = "live"
MAX_CAMERAS = 400
MAX_POINTS = 1_500
MAX_GAUSSIANS = 100_000
MAX_SEEDS = 200_000
#: Nineteen intermediate exports; the trainer's final PLY supplies snapshot twenty.
TRAIN_FRACTIONS: tuple[float, ...] = tuple(i / 20 for i in range(1, 20))
#: A line the parser accepts is at most this long, whatever wrote it.
MAX_LINE = 96_000
_INT16 = 32_767.0

Log = Callable[[str], None]

#: One sequence across every watcher in the process, so a line's `seq` only goes up.
_SEQ = itertools.count(1)


# --- cameras ------------------------------------------------------------------------


def snapshot_every(frames: int) -> int:
    """`--Mapper.snapshot_images_freq`: about sixty snapshots over a full solve.

    A snapshot rewrites the whole reconstruction, so one per registered image would be
    thousands of files for a long video; the watcher only reads one every few seconds
    anyway, and deletes the ones it has passed.
    """
    return max(1, math.ceil(max(frames, 1) / 60))


def _unit(vectors: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return np.asarray(vectors / np.where(norms > 0, norms, 1.0), dtype=np.float64)


def _read_points_sample(
    path: Path, limit: int, seed: int = 0
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.uint8], int]:
    """(xyz, rgb, total) for a sample of `points3D.bin`, preferring well-tracked points.

    One pass over the file in memory: a record is 43 bytes of point and a track whose
    length it states, so it cannot be read as one array. Raises on a truncated file,
    which is what a snapshot still being written looks like.
    """
    raw = path.read_bytes()
    (count,) = struct.unpack_from("<Q", raw, 0)
    offset = 8
    record = struct.Struct("<Q3d3BdQ")  # id, xyz, rgb, error, track length: 51 bytes
    rows: list[tuple[Any, ...]] = []
    for _ in range(count):
        row = record.unpack_from(raw, offset)
        rows.append(row)
        offset += record.size + 8 * row[8]
    if offset > len(raw):
        raise ValueError(f"{path} is truncated")
    table = np.asarray(rows, dtype=np.float64).reshape(-1, 9)
    xyz = table[:, 1:4]
    rgb = table[:, 4:7].astype(np.uint8)
    tracks = table[:, 8]
    candidates = np.flatnonzero(tracks >= 3)
    if candidates.size < min(limit, count):
        candidates = np.arange(count)
    if candidates.size > limit:
        candidates = np.sort(np.random.default_rng(seed).choice(candidates, limit, replace=False))
    return xyz[candidates], rgb[candidates], int(count)


def _b64(array: npt.NDArray[Any]) -> str:
    return base64.b64encode(np.ascontiguousarray(array).tobytes()).decode("ascii")


def encode_model(
    model: sfm.Model,
    points: npt.NDArray[np.float64],
    colours: npt.NDArray[np.uint8],
    *,
    total_points: int | None = None,
    frames: int | None = None,
    final: bool = False,
    max_cameras: int = MAX_CAMERAS,
) -> dict[str, Any]:
    """The `live-cameras` payload for one model: cameras and a point sample, quantised.

    `cameras` is base64 of 12 bytes per camera, little-endian: int16 x, y, z of the
    centre (`origin + q / 32767 * scale`), then int8 x, y, z of the view direction and of
    the camera's up (`/ 127`). `points` is 9 bytes per point: int16 x, y, z, then uint8
    r, g, b. Cameras are in image-name order -- capture order, for frames cut from a video.
    """
    images = list(model.images)
    if len(images) > max_cameras:
        keep = np.unique(np.linspace(0, len(images) - 1, max_cameras).round().astype(int))
        images = [images[int(i)] for i in keep]
    if images:
        rotations = np.stack([image.rotation for image in images])
        centres = np.stack([image.centre for image in images])
        # COLMAP cameras look down +z with +y down the image: the view direction in the
        # world is R's third row, and the camera's up is minus its second.
        forward = _unit(rotations[:, 2, :])
        up = _unit(-rotations[:, 1, :])
    else:
        centres = np.zeros((0, 3))
        forward = up = np.zeros((0, 3))
    anchor = centres if len(centres) else points
    origin = np.median(anchor, axis=0) if len(anchor) else np.zeros(3)
    reach = float(np.max(np.linalg.norm(centres - origin, axis=1))) if len(centres) else 0.0
    if len(points):
        distance = np.linalg.norm(points - origin, axis=1)
        # A stray point hundreds of units out would cost every other point its precision.
        limit = max(reach, float(np.percentile(distance, 98)) * 1.5, 1e-6)
        inside = distance <= limit
        points, colours = points[inside], colours[inside]
        reach = max(reach, float(distance[inside].max()) if inside.any() else 0.0)
    scale = max(reach, 1e-6) * 1.001
    q_cam = np.round((centres - origin) / scale * _INT16).astype("<i2")
    q_dir = np.round(np.hstack([forward, up]) * 127.0).astype("<i1")
    cam_bytes = np.hstack([q_cam.view(np.uint8).reshape(-1, 6), q_dir.view(np.uint8)])
    q_pts = np.round((points - origin) / scale * _INT16).astype("<i2")
    pt_bytes = np.hstack([q_pts.view(np.uint8).reshape(-1, 6), colours.astype(np.uint8)])
    camera = model.cameras[0] if model.cameras else None
    estimate = sfm.camera_up(model)
    fy = (
        dict(zip(camera.param_names, camera.params, strict=False)).get("fy", camera.focal_px)
        if camera
        else 0.0
    )
    return {
        "v": 1,
        "seq": next(_SEQ),
        "final": final,
        "registered": model.registered,
        "frames": frames,
        "origin": [round(float(v), 6) for v in origin],
        "scale": round(scale, 6),
        "up": None if estimate is None else [round(v, 5) for v in estimate.up],
        "aspect": (
            round(camera.width / camera.height, 4) if camera and camera.height > 0 else None
        ),
        "fovY": round(math.degrees(2 * math.atan(camera.height / (2 * fy))), 4)
        if camera and camera.height > 0 and fy > 0
        else None,
        "cameraCount": len(images),
        "cameras": _b64(cam_bytes.reshape(-1)),
        "pointCount": int(points.shape[0]),
        "pointsTotal": int(total_points if total_points is not None else points.shape[0]),
        "points": _b64(pt_bytes.reshape(-1)),
    }


def read_snapshot(
    directory: Path,
    *,
    frames: int | None = None,
    final: bool = False,
    max_cameras: int = MAX_CAMERAS,
    max_points: int = MAX_POINTS,
) -> dict[str, Any]:
    """`encode_model` of a COLMAP model directory. Raises while it is still being written."""
    import distortion

    model = distortion.projection_model(sfm.read_model(directory), directory)
    points, colours, total = _read_points_sample(directory / "points3D.bin", max_points)
    return encode_model(
        model,
        points,
        colours,
        total_points=total,
        frames=frames,
        final=final,
        max_cameras=max_cameras,
    )


def cameras_line(payload: Mapping[str, Any]) -> str:
    return CAMERAS_TAG + json.dumps(payload, separators=(",", ":"))


def emit_model(
    log: Log,
    directory: Path,
    *,
    frames: int | None = None,
    final: bool = True,
    max_cameras: int = MAX_CAMERAS,
    max_points: int = MAX_POINTS,
) -> dict[str, Any] | None:
    """Log one `live-cameras` line for a finished model -- for any mapper, not just this one.

    Never raises: a line the viewer does not get is a line the viewer does not draw, and
    must not fail a pose solve that has just succeeded.
    """
    try:
        payload = read_snapshot(
            directory,
            frames=frames,
            final=final,
            max_cameras=max_cameras,
            max_points=max_points,
        )
    except (OSError, ValueError, struct.error) as error:
        log(f"live: could not read the model at {directory.name} for the viewer: {error}")
        return None
    log(cameras_line(payload))
    return payload


class MapperWatch:
    """A thread that logs the newest mapper snapshot, at most once every `every_s`.

    Use it around the mapper run: `with MapperWatch(dir, ctx.log, frames=n): ctx.run(...)`.
    The directory is created on entry (COLMAP writes into it but does not make it) and
    removed on exit. Snapshots the watcher has moved past are deleted as it goes, so a
    long solve does not fill the disk with copies of itself.
    """

    def __init__(
        self,
        directory: Path,
        log: Log,
        *,
        frames: int | None = None,
        every_s: float = 5.0,
        poll_s: float = 1.0,
        enabled: bool = True,
        clock: Callable[[], float] = time.monotonic,
        max_cameras: int = MAX_CAMERAS,
        max_points: int = MAX_POINTS,
    ) -> None:
        self.directory = directory
        self._log = log
        self._frames = frames
        self._every_s = every_s
        self._poll_s = poll_s
        self._enabled = enabled
        self._clock = clock
        self._max_cameras = max_cameras
        self._max_points = max_points
        self._last_emit = float("-inf")
        self._last_seen: tuple[float, str] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.emitted = 0

    def __enter__(self) -> MapperWatch:
        if not self._enabled:
            return self
        if self.directory.exists():
            shutil.rmtree(self.directory)
        self.directory.mkdir(parents=True)
        self._thread = threading.Thread(target=self._run, daemon=True, name="live-cameras")
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=30.0)
        shutil.rmtree(self.directory, ignore_errors=True)

    def _run(self) -> None:
        while not self._stop.wait(self._poll_s):
            with contextlib.suppress(Exception):  # watching must never fail the stage
                self.poll()

    def _snapshots(self) -> list[tuple[float, Path]]:
        found: list[tuple[float, Path]] = []
        with contextlib.suppress(OSError):
            for entry in self.directory.iterdir():
                points = entry / "points3D.bin"
                with contextlib.suppress(OSError):
                    found.append((points.stat().st_mtime, entry))
        return sorted(found, key=lambda item: (item[0], item[1].name))

    def poll(self) -> bool:
        """Log the newest snapshot if one is due. True when a line was logged."""
        if self._clock() - self._last_emit < self._every_s:
            return False
        snapshots = self._snapshots()
        if not snapshots:
            return False
        mtime, newest = snapshots[-1]
        if self._last_seen == (mtime, newest.name):
            return False
        try:
            payload = read_snapshot(
                newest,
                frames=self._frames,
                max_cameras=self._max_cameras,
                max_points=self._max_points,
            )
        except (OSError, ValueError, struct.error):
            return False  # still being written; the next tick reads it
        self._log(cameras_line(payload))
        self._last_emit = self._clock()
        self._last_seen = (mtime, newest.name)
        self.emitted += 1
        for _mtime, older in snapshots[:-1]:
            shutil.rmtree(older, ignore_errors=True)
        return True


# --- splats -------------------------------------------------------------------------


def train_ply_steps(max_steps: int, fractions: Iterable[float] = TRAIN_FRACTIONS) -> list[int]:
    """The extra `--ply_steps`, unscaled like `max_steps` (the trainer scales them all)."""
    steps = {int(max_steps * fraction) for fraction in fractions if 0.0 < fraction < 1.0}
    return sorted(step for step in steps if 0 < step < max_steps)


def ply_indices(live_steps: Iterable[int], steps_scaler: float) -> set[int]:
    """The file indices v1.5.3 writes for them: `point_cloud_{int(s * f) - 1}.ply`."""
    return {int(step * steps_scaler) - 1 for step in live_steps if int(step * steps_scaler) > 0}


def snapshot_cameras(sparse: Path) -> dict[str, Any]:
    """Read training centres/focal once; old or hand-made datasets may lack a model."""
    try:
        import distortion

        model = distortion.projection_model(sfm.read_model(sparse), sparse)
        return {
            "camera_centres": np.array(
                [image.centre for image in model.images], dtype=np.float64
            ).reshape(-1, 3),
            "focal_px": float(np.median([camera.focal_px for camera in model.cameras]))
            if model.cameras
            else 1.0,
        }
    except (OSError, ValueError, struct.error):
        return {}


_PLY_STEP = re.compile(r"point_cloud_(\d+)\.ply$")


@dataclass(frozen=True)
class _Pending:
    index: int
    path: Path
    size: int


class SplatWatch:
    """A thread that turns each intermediate PLY into a small SPZ in `checkpoint/live/`.

    `indices` are the intermediate file indices to snapshot (`ply_indices`). The final
    PLY is also packed on exit, read-only, for the stage to consume afterward. A file
    is packed once its size has held still between two polls (the trainer writes it in
    one go, but a reader can still land in the middle). A short-file failure is retried.
    On exit whatever is still pending is packed, and every intermediate PLY is removed.

    Full SH/LOD tiles are optional: after the thumbnail at 25%, 50%, 75% and final,
    package only the newest PLY into a staged directory, then rotate `live/tiles/<step>`.
    A one-thread CPU child uses the existing scan packer and can be killed at the next
    snapshot deadline.
    The final read-only pack runs on this watcher too, with a 120-second ceiling.
    """

    def __init__(
        self,
        ply_dir: Path,
        live_dir: Path,
        log: Log,
        *,
        indices: Iterable[int],
        total: int,
        key_prefix: str,
        up: Sequence[float] | None = None,
        camera_centres: npt.NDArray[np.float64] | None = None,
        focal_px: float = 1.0,
        max_gaussians: int = MAX_GAUSSIANS,
        poll_s: float = 2.0,
        enabled: bool = True,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._ply_dir = ply_dir
        self._live_dir = live_dir
        self._log = log
        self._indices = set(indices)
        self._total = total
        # The trainer floors both unscaled steps and steps_scaler. Choose the existing
        # export nearest each quarter, avoiding a second rounding scheme here.
        self._tile_indices = {
            min(self._indices, key=lambda i: (abs(i + 1 - total * fraction), i))
            for fraction in (0.25, 0.5, 0.75)
            if self._indices
        }
        self._key_prefix = key_prefix.rstrip("/")
        self._up = None if up is None else [round(float(v), 5) for v in up]
        self._max_gaussians = max_gaussians
        self._camera_centres = camera_centres
        self._focal_px = focal_px
        self._poll_s = poll_s
        self._enabled = enabled and bool(self._indices)
        self._now = now
        self._sizes: dict[int, int] = {}
        self._done: set[int] = set()
        self._final_index: int | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._started = time.monotonic()
        self._tiles_seconds = 0.0
        self._tiles_warned = False
        self.emitted: list[dict[str, Any]] = []

    def __enter__(self) -> SplatWatch:
        # This attempt's snapshots only: an earlier attempt's (or the preview's, on a
        # Refine) would otherwise be uploaded again as if they were this run's.
        shutil.rmtree(self._live_dir, ignore_errors=True)
        if self._enabled:
            self._thread = threading.Thread(target=self._run, daemon=True, name="live-splat")
            self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._thread is not None:
            self._stop.set()
            # The final read-only pack also runs on the watcher, after training exits.
            # Each child has a hard timeout; no unbounded packer can hold this join.
            self._thread.join()

    def _finish(self) -> None:
        with contextlib.suppress(Exception):
            remaining = self._intermediates()
            # After a crash the newest file is an intermediate, never a final result.
            if remaining and remaining[-1][0] not in self._indices:
                self._final_index = remaining[-1][0]
            self.poll(settled=True)
            if self._final_index is not None and self._final_index not in self._done:
                index, path = remaining[-1]
                self._pack(_Pending(index, path, path.stat().st_size))
        for index, path in self._intermediates():
            if index in self._indices and index != self._final_index:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)

    def _run(self) -> None:
        while not self._stop.wait(self._poll_s):
            with contextlib.suppress(Exception):  # watching must never fail the stage
                self.poll()
        self._finish()

    def _intermediates(self) -> list[tuple[int, Path]]:
        found: list[tuple[int, Path]] = []
        with contextlib.suppress(OSError):
            for path in self._ply_dir.glob("point_cloud_*.ply"):
                match = _PLY_STEP.search(path.name)
                if match is not None:
                    found.append((int(match.group(1)), path))
        return sorted(found)

    def poll(self, *, settled: bool = False) -> bool:
        """Pack every ready intermediate PLY. True when at least one was logged.

        `settled` skips the size check: the trainer has exited, so nothing is still
        being written.
        """
        with self._lock:
            ready: list[_Pending] = []
            for index, path in self._intermediates():
                if index not in self._indices or index in self._done:
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if settled or (size > 0 and self._sizes.get(index) == size):
                    ready.append(_Pending(index, path, size))
                self._sizes[index] = size
            if not ready:
                return False
            packed = [self._pack(pending) for pending in ready]
            return any(packed)

    def _pack(self, pending: _Pending) -> bool:
        step = pending.index + 1
        name = f"splat_{step:06d}_{int(self._now())}.spz"
        try:
            kept, of, size = snapshot_splat(
                pending.path,
                self._live_dir / name,
                max_gaussians=self._max_gaussians,
                camera_centres=self._camera_centres,
                focal_px=self._focal_px,
            )
        except (SplatFormatError, OSError, ValueError, KeyError) as error:
            self._sizes.pop(pending.index, None)
            if isinstance(error, KeyError):
                # A PLY without the columns a splat has will never pack; say so once.
                self._done.add(pending.index)
                self._log(f"live: {pending.path.name} is not a splat this can pack: {error}")
            return False
        self._done.add(pending.index)
        payload = {
            "v": 1,
            "step": step,
            "total": self._total,
            "count": kept,
            "of": of,
            "bytes": size,
            "key": f"{self._key_prefix}/{name}",
            "up": self._up,
        }
        self._log(SPLAT_TAG + json.dumps(payload, separators=(",", ":")))
        self.emitted.append(payload)
        self._pack_tiles(pending)
        if pending.index != self._final_index:
            pending.path.unlink(missing_ok=True)
        return True

    def _tiles_skip(self, reason: str) -> None:
        if not self._tiles_warned:
            self._tiles_warned = True
            with contextlib.suppress(Exception):
                self._log(f"live: LOD tiles skipped: {reason}")

    def _tiles_budget(self, pending: _Pending) -> float:
        if pending.index == self._final_index:
            return TILES_TIMEOUT_S
        # Never package a backlog. Keep all small thumbnails, but spend the LOD budget
        # only on the newest PLY while the trainer is still running.
        if self._stop.is_set() or any(i > pending.index for i, _ in self._intermediates()):
            return 0.0
        elapsed = time.monotonic() - self._started
        next_index = min((i for i in self._indices if i > pending.index), default=self._total - 1)
        interval = elapsed * (next_index - pending.index) / (pending.index + 1)
        return min(TILES_TIMEOUT_S, interval)

    def _convert_tiles(self, pending: _Pending, staged: Path, budget: float) -> dict[str, Any]:
        command = [
            sys.executable,
            str(Path(__file__).with_name("live_tiles.py")),
            str(pending.path),
            str(staged),
        ]
        deadline = time.monotonic() + budget
        with subprocess.Popen(  # noqa: S603 - fixed local helper, no shell
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={
                **os.environ,
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
            },
        ) as child:
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    superseded = pending.index != self._final_index and (
                        self._stop.is_set()
                        or any(i > pending.index for i, _ in self._intermediates())
                    )
                    if remaining <= 0 or superseded:
                        raise subprocess.TimeoutExpired(command, budget)
                    try:
                        stdout, stderr = child.communicate(timeout=min(0.25, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if child.returncode:
                    raise subprocess.CalledProcessError(child.returncode, command, stderr=stderr)
                stats: dict[str, Any] = json.loads(stdout)
                return stats
            finally:
                if child.poll() is None:
                    child.kill()
                child.communicate()

    def _pack_tiles(self, pending: _Pending) -> None:
        if pending.index != self._final_index and pending.index not in self._tile_indices:
            return
        budget = self._tiles_budget(pending)
        if budget <= 0 or (pending.index != self._final_index and budget <= self._tiles_seconds):
            self._tiles_skip("pack time exceeds the next snapshot interval")
            return
        started = time.monotonic()
        try:
            # Beside the PLY, outside checkpoint/: the syncer must never see partial
            # GLBs or the packer's scratch files. Killing the child cleans both here.
            with tempfile.TemporaryDirectory(prefix="live-tiles-", dir=self._ply_dir.parent) as tmp:
                staged = Path(tmp) / "tiles"
                stats = self._convert_tiles(pending, staged, budget)
                seconds = time.monotonic() - started
                step = pending.index + 1
                payload = {
                    "v": 1,
                    "key": f"{self._key_prefix}/tiles/{step}/tileset.json",
                    "step": step,
                    "final": pending.index == self._final_index,
                    **stats,
                    "seconds": round(seconds, 3),
                }
                if not _valid_tiles(payload):
                    raise ValueError("invalid packer stats")
                root = self._live_dir / "tiles"
                root.mkdir(parents=True, exist_ok=True)
                staged.replace(root / str(step))
                self._tiles_seconds = seconds
                for previous in root.iterdir():
                    if previous.name != str(step) and previous.is_dir():
                        shutil.rmtree(previous)
                self._log(TILES_TAG + json.dumps(payload, separators=(",", ":")))
        except subprocess.TimeoutExpired:
            self._tiles_seconds = max(self._tiles_seconds, budget)
            self._tiles_skip("pack time exceeds the next snapshot interval")
        except Exception as error:
            self._tiles_skip(type(error).__name__)


def write_seeds(
    xyz: npt.NDArray[Any],
    rgb: npt.NDArray[Any],
    directory: Path,
    log: Log,
    *,
    key_prefix: str,
    source: npt.NDArray[Any] | None = None,
) -> dict[str, Any] | None:
    """Write a deterministic 10-byte point preview without touching the trainer's RNG.

    Source codes are 0 SfM, 1 dense, 2 preview seed. Dense initialization can call this
    same writer after adding its points. Counts describe the full input, not the sample.
    This optional observation must never interrupt training, including a broken log sink.
    """
    try:
        xyz = np.asarray(xyz, dtype=np.float64)
        rgb = np.asarray(rgb, dtype=np.uint8)
        codes = (
            np.zeros(len(xyz), dtype=np.uint8)
            if source is None
            else np.asarray(source, dtype=np.uint8)
        )
        if xyz.shape != (len(xyz), 3) or rgb.shape != xyz.shape or codes.shape != (len(xyz),):
            return None
        valid = np.isfinite(xyz).all(axis=1) & (codes <= 2)
        xyz, rgb, codes = xyz[valid], rgb[valid], codes[valid]
        total = len(xyz)
        if not total:
            return None
        counts = {
            name: int(np.count_nonzero(codes == i))
            for i, name in enumerate(("sfm", "dense", "seed"))
        }
        origin = (xyz.min(axis=0) + xyz.max(axis=0)) / 2
        scale = max(float(np.abs(xyz - origin).max()), 1e-9)
        chosen = np.linspace(0, total - 1, min(total, MAX_SEEDS), dtype=np.int64)
        packed = np.empty(
            len(chosen), dtype=[("xyz", "<i2", (3,)), ("rgb", "u1", (3,)), ("source", "u1")]
        )
        packed["xyz"] = np.rint((xyz[chosen] - origin) * _INT16 / scale).astype("<i2")
        packed["rgb"], packed["source"] = rgb[chosen], codes[chosen]
        directory.mkdir(parents=True, exist_ok=True)
        partial = directory / "seeds.bin.part"
        partial.write_bytes(packed.tobytes())
        partial.replace(directory / "seeds.bin")
        payload = {
            "v": 1,
            "key": f"{key_prefix.rstrip('/')}/seeds.bin",
            "count": len(chosen),
            "of": total,
            "sources": counts,
            "origin": origin.tolist(),
            "scale": scale,
            "bytes": packed.nbytes,
        }
        log(SEEDS_TAG + json.dumps(payload, separators=(",", ":"), allow_nan=False))
        return payload
    except Exception:
        return None


def emit_seeds(
    sparse: Path,
    directory: Path,
    log: Log,
    *,
    key_prefix: str,
    seeded: int = 0,
    enabled: bool = True,
) -> None:
    """The dataset already contains init_seed's appended points; do not append them twice."""
    if not enabled:
        return
    with contextlib.suppress(Exception):
        points = sfm.read_points3d(sparse / "points3D.bin")
        source = np.zeros(len(points), dtype=np.uint8)
        if seeded:
            source[-seeded:] = 2
        write_seeds(points.xyz, points.rgb, directory, log, key_prefix=key_prefix, source=source)


# --- reading the lines back ---------------------------------------------------------


def _floats(value: object, count: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == count
        and all(isinstance(v, int | float) and math.isfinite(v) for v in value)
    )


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _valid_cameras(payload: Mapping[str, Any]) -> bool:
    cameras, points = payload.get("cameras"), payload.get("points")
    return (
        payload.get("v") == 1
        and isinstance(cameras, str)
        and isinstance(points, str)
        and len(cameras) + len(points) <= MAX_LINE
        and _floats(payload.get("origin"), 3)
        and isinstance(payload.get("scale"), int | float)
        and float(payload["scale"]) > 0
        and (payload.get("up") is None or _floats(payload.get("up"), 3))
        and _count(payload.get("cameraCount"))
        and _count(payload.get("pointCount"))
        and len(cameras) == 4 * math.ceil(12 * payload["cameraCount"] / 3)
        and len(points) == 4 * math.ceil(9 * payload["pointCount"] / 3)
    )


def _valid_splat(payload: Mapping[str, Any]) -> bool:
    key = payload.get("key")
    return (
        payload.get("v") == 1
        and isinstance(key, str)
        and len(key) <= 512
        and key.startswith("runs/")
        and re.search(rf"/checkpoint(?:-a[1-9][0-9]*)?/{LIVE_DIR}/", key) is not None
        and key.endswith(".spz")
        and ".." not in key
        and _count(payload.get("step"))
        and _count(payload.get("count"))
        and (payload.get("total") is None or _count(payload.get("total")))
        and (payload.get("up") is None or _floats(payload.get("up"), 3))
    )


def _valid_tiles(payload: Mapping[str, Any]) -> bool:
    key = payload.get("key")
    return (
        payload.get("v") == 1
        and isinstance(key, str)
        and len(key) <= 512
        and key.startswith("runs/")
        and _count(payload.get("step"))
        and re.search(
            rf"/checkpoint(?:-a[1-9][0-9]*)?/{LIVE_DIR}/tiles/{payload.get('step')}/tileset\.json$",
            key,
        )
        is not None
        and ".." not in key
        and "\\" not in key
        and "%" not in key
        and "//" not in key
        and isinstance(payload.get("final"), bool)
        and all(_count(payload.get(k)) for k in ("step", "gaussians", "tiles", "bytes"))
        and _optional_number(payload.get("seconds"))
        and payload.get("seconds") is not None
        and payload["seconds"] >= 0
        and len(json.dumps(payload)) < 1024
        and _finite_tree(payload)
    )


def _valid_seeds(payload: Mapping[str, Any]) -> bool:
    key, sources = payload.get("key"), payload.get("sources")
    return (
        payload.get("v") == 1
        and isinstance(key, str)
        and len(key) <= 512
        and key.startswith("runs/")
        and re.search(rf"/checkpoint(?:-a[1-9][0-9]*)?/{LIVE_DIR}/", key) is not None
        and key.endswith("/seeds.bin")
        and ".." not in key
        and _count(payload.get("count"))
        and payload["count"] <= MAX_SEEDS
        and _count(payload.get("of"))
        and payload["of"] >= payload["count"]
        and payload.get("bytes") == payload["count"] * 10
        and _floats(payload.get("origin"), 3)
        and isinstance(payload.get("scale"), int | float)
        and math.isfinite(payload["scale"])
        and payload["scale"] > 0
        and isinstance(sources, dict)
        and all(_count(sources.get(k)) for k in ("sfm", "dense", "seed"))
        and sum(sources[k] for k in ("sfm", "dense", "seed")) == payload["of"]
    )


def _finite_tree(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_finite_tree(item) for item in value.values())
    if isinstance(value, list):
        return all(_finite_tree(item) for item in value)
    return True


def _optional_number(value: Any) -> bool:
    return value is None or (
        isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    )


def _valid_rule(value: Any) -> bool:
    return value is None or (
        isinstance(value, dict)
        and _count(value.get("every"))
        and value["every"] > 0
        and _count(value.get("window"))
        and value["window"] > 0
        and _optional_number(value.get("minGainDb"))
        and value.get("minGainDb") is not None
        and value["minGainDb"] >= 0
    )


def _valid_train(payload: Mapping[str, Any]) -> bool:
    kind = payload.get("k")
    if payload.get("v") != 1 or kind not in ("s", "e", "p", "r", "x"):
        return False
    if payload.get("split") not in (None, "val", "train"):
        return False
    if kind != "p" and not _count(payload.get("step")):
        return False
    if any(
        payload.get(key) is not None and not isinstance(payload[key], str)
        for key in ("run", "block", "decision")
    ):
        return False
    if kind == "s":
        loss = payload.get("loss")
        if loss is not None and (
            not isinstance(loss, dict) or not all(_optional_number(v) for v in loss.values())
        ):
            return False
    counts = (
        "gs",
        "sh",
        "count",
        "maxSteps",
        "refineStart",
        "refineStop",
        "refineEvery",
        "capMax",
        "shDegree",
        "shInterval",
    )
    return (
        all(payload.get(key) is None or _count(payload[key]) for key in counts)
        and all(
            _optional_number(payload.get(key)) for key in ("t", "lr", "its", "mem", "psnr", "gain")
        )
        and _valid_rule(payload.get("rule"))
        and len(json.dumps(payload)) < 1024
        and _finite_tree(payload)
    )


def _valid_plan(payload: Mapping[str, Any]) -> bool:
    return (
        payload.get("v") == 1
        and _count(payload.get("stepsMax"))
        and all(
            payload.get(key) is None or _count(payload[key])
            for key in ("cap", "refineStop", "blocks", "frames", "sparse", "attempt")
        )
        and all(
            _optional_number(payload.get(key))
            for key in ("scheduleFactor", "cardGb", "usdPerHour", "metresPerUnit")
        )
        and _valid_rule(payload.get("rule"))
        and len(json.dumps(payload)) < 2048
        and _finite_tree(payload)
    )


def _valid_model(payload: Mapping[str, Any]) -> bool:
    return (
        payload.keys() == {"phase", "done", "total", "attempt"}
        and payload["phase"] in MODEL_PHASES
        and all(_count(payload[key]) for key in ("done", "total", "attempt"))
        and payload["done"] < payload["total"] <= 1000
        and 0 < payload["attempt"] <= 2**31 - 1
    )


_TAGS: tuple[tuple[str, str, Callable[[Mapping[str, Any]], bool]], ...] = (
    ("model", MODEL_TAG, _valid_model),
    ("seeds", SEEDS_TAG, _valid_seeds),
    ("cameras", CAMERAS_TAG, _valid_cameras),
    ("splat", SPLAT_TAG, _valid_splat),
    ("tiles", TILES_TAG, _valid_tiles),
    ("train", TRAIN_TAG, _valid_train),
    ("plan", PLAN_TAG, _valid_plan),
)


def _decode(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def parse_line(line: str, following: Sequence[str] = ()) -> tuple[str, dict[str, Any]] | None:
    """(kind, payload) for cameras, splats, training or a run plan; None if invalid.

    A provider's log service may split one long line across entries, which the tail
    turns into consecutive lines; when a tagged line does not parse by itself, the lines
    after it are joined on until it does (or `MAX_LINE` is reached).
    """
    for kind, tag, valid in _TAGS:
        at = line.find(tag)
        if at < 0:
            continue
        text = line[at + len(tag) :]
        payload = _decode(text)
        for extra in following:
            if payload is not None or len(text) > MAX_LINE:
                break
            text += extra
            payload = _decode(text)
        if payload is not None and len(text) <= MAX_LINE and valid(payload):
            return kind, payload
        return None
    return None


def latest(text: str) -> dict[str, dict[str, Any]]:
    """The newest valid line of each kind in a log: `{"cameras": ..., "splat": ...}`."""
    found: dict[str, dict[str, Any]] = {}
    lines = text.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        line = lines[index]
        if "live-" not in line:
            continue
        parsed = parse_line(line, lines[index + 1 : index + 8])
        if parsed is not None and parsed[0] not in found:
            found[parsed[0]] = parsed[1]
            if len(found) == len(_TAGS):
                break
    return found


def decode_cameras(
    payload: Mapping[str, Any],
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """(centres, forward, up) back out of a `live-cameras` payload. For tests and tools."""
    raw = np.frombuffer(base64.b64decode(payload["cameras"]), dtype=np.uint8).reshape(-1, 12)
    q = raw[:, :6].copy().view("<i2").astype(np.float64)
    d = raw[:, 6:].copy().view("<i1").astype(np.float64) / 127.0
    origin = np.asarray(payload["origin"], dtype=np.float64)
    centres = origin + q / _INT16 * float(payload["scale"])
    return centres, d[:, :3], d[:, 3:]


def records(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Every valid live record in log order, including all training and snapshot lines."""
    lines = text.splitlines()
    result = []
    for index, line in enumerate(lines):
        if "live-" not in line:
            continue
        parsed = parse_line(line, lines[index + 1 : index + 8])
        if parsed is not None:
            result.append(parsed)
    return result
