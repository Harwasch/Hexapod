"""Fill only empty depth pixels, where other cameras support the fitted depth."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

import numpy as np

import fill_depth
import guess_fit
import more_partners
import sfm
from contracts import StageContext
from fill_depth import F64
from guess_votes import STEP_M, Packed, View, accepted, good_depth, pack

# Measured on three scans. Beyond these ranges neither source earned the extra fill.
LIDAR_M, GUESS_M = 7.0, 8.0
TIMEOUT_S = 15 * 60  # From launch, including time spent making the photo depth.


def _cameras(sparse: Path, directory: Path) -> list[sfm.Image]:
    """Give the model the undistorted cameras in photo order, without any tracks."""
    cameras = {c.id: c for c in sfm._read_cameras(sparse / "cameras.bin")}
    images = sorted(sfm._read_images(sparse / "images.bin"), key=lambda i: i.name)
    intrinsics = np.tile(np.eye(3), (len(images), 1, 1))
    extrinsics = np.tile(np.eye(4), (len(images), 1, 1))
    for i, image in enumerate(images):
        camera = cameras[image.camera_id]
        p = dict(zip(camera.param_names, camera.params, strict=True))
        intrinsics[i, 0] = [camera.focal_px, 0, p["cx"]]
        intrinsics[i, 1] = [0, p.get("fy", camera.focal_px), p["cy"]]
        extrinsics[i, :3, :3] = image.rotation
        extrinsics[i, :3, 3] = image.tvec
    np.savez(
        directory / "cameras.npz",
        names=[i.name for i in images],
        extrinsics=extrinsics,
        intrinsics=intrinsics,
    )
    return images


def _lens(dmap: fill_depth.DepthMap) -> F64:
    """OpenMVS scales the full photo lens about pixel centres."""
    k = dmap.k.copy()
    scale = np.array(dmap.depth.shape[::-1]) / dmap.image_size
    k[:2, 2] += 0.5
    k[:2] *= scale[:, None]
    k[:2, 2] -= 0.5
    return k


def _stage(path: Path, directory: Path, guess: Packed, scale: float) -> tuple[int, int]:
    """At full resolution check for existing depth again, including unsampled pixels."""
    dmap = fill_depth.read_dmap(path)
    holes = dmap.depth <= 0
    empty = int(holes.sum())
    if not guess.any():
        return empty, 0
    full = guess_fit.bigger(guess.astype(np.float32) * STEP_M * scale, dmap.depth.shape)
    new = holes & (full > 0)
    if not new.any():
        return empty, 0
    dmap.depth[new] = full[new]
    if dmap.normal is not None:
        dmap.normal[new] = guess_fit.normals(dmap.depth, _lens(dmap))[new]
    if dmap.confidence is not None:
        dmap.confidence[new] = fill_depth.CONFIDENCE
    fill_depth.write_dmap(directory / path.name, dmap)
    return empty, int(new.sum())


def _publish(paths: list[Path], directory: Path) -> None:
    """Keep links to the originals until every replacement has succeeded."""
    backups = directory / "originals"
    backups.mkdir()
    changed = [path for path in paths if (directory / path.name).exists()]
    for path in changed:
        (backups / path.name).hardlink_to(path)
    try:
        for path in changed:
            (directory / path.name).replace(path)
    except BaseException:
        for path in changed:
            (backups / path.name).replace(path)
        raise


class Guesser:
    """Run depth alongside matching and own the child until the build is done."""

    def __init__(self, ctx: StageContext) -> None:
        self.ctx = ctx
        self.scales: dict[Path, float] = {}
        self._work: tempfile.TemporaryDirectory[str] | None = None
        self._child: subprocess.Popen[bytes] | None = None
        self._watch: ThreadPoolExecutor | None = None
        self._elapsed: Future[float] | None = None

    def _kill(self) -> None:
        if self._child is not None and self._child.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(self._child.pid, signal.SIGKILL)
            self._child.wait()

    def _wait(self, child: subprocess.Popen[bytes], start: float) -> float:
        """Enforce the deadline even if densification itself takes longer."""
        try:
            status = child.wait(timeout=max(0, TIMEOUT_S - (time.monotonic() - start)))
        except subprocess.TimeoutExpired as error:
            self._kill()
            raise TimeoutError("model timed out") from error
        said = self.ctx.work_dir / "guess.log"
        last = said.read_text(errors="replace").strip().rpartition("\n")[2][:200]
        if status:
            raise RuntimeError(f"model exited with status {status}: {last}")
        self.ctx.log(f"guess depth: {last}")
        return time.monotonic() - start

    def beside(self, command: list[str]) -> None:
        """Estimate depth on the card the model shares. Should that fail while the model may
        hold the memory, the model gives way and the depth gets the card to itself."""
        shared = self._child is not None and self._child.poll() is None
        before = set(more_partners.maps(self.ctx.work_dir))
        try:
            self.ctx.run(command)
        except subprocess.CalledProcessError as error:
            if not shared:
                raise
            self.close()
            # A saved map would be loaded and not estimated again, whole or half-written.
            for path in set(more_partners.maps(self.ctx.work_dir)) - before:
                path.unlink(missing_ok=True)
            self.ctx.log(
                f"guess fill skipped: depth failed beside it ({error.returncode}), "
                "estimating again without it"
            )
            self.ctx.run(command)

    def close(self) -> None:
        self._kill()
        self._elapsed = None
        if self._watch is not None:
            self._watch.shutdown()
        if self._work is not None:
            self._work.cleanup()

    def _failed(self, step: str, error: Exception) -> None:
        # File paths may contain private names.
        reason = type(error).__name__
        if isinstance(error, OSError) and error.strerror:
            reason = error.strerror
        elif isinstance(error, (RuntimeError, TimeoutError, ValueError)):
            reason = str(error).splitlines()[0][:260] if str(error) else reason
        self.ctx.log(f"guess fill skipped at {step}: {reason}")

    def start(self) -> None:
        """Start a separate process group so an aborted build can stop it all."""
        python = os.environ.get("GUESS_PYTHON")
        if not python:
            self.ctx.log("guess fill skipped: GUESS_PYTHON is unset")
            return
        try:
            dense = self.ctx.work_dir
            self._work = tempfile.TemporaryDirectory(dir=dense, ignore_cleanup_errors=True)
            directory = Path(self._work.name)
            self._images = _cameras(dense / "sparse", directory)
            threads = max(1, int(self.ctx.param("threads", 4)))
            script = Path(__file__).with_name("guess_depth.py").resolve()
            with (dense / "guess.log").open("wb") as log:
                start = time.monotonic()
                self._child = subprocess.Popen(  # noqa: S603
                    [python, str(script), str(threads)],
                    cwd=directory,
                    env={**os.environ, "HF_HUB_OFFLINE": "1"},
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            self._watch = ThreadPoolExecutor(1)
            self._elapsed = self._watch.submit(self._wait, self._child, start)
        except Exception as error:
            self.close()
            self._failed("launch", error)

    def fill(self, measured: float | None, threads: int = 1) -> None:
        """Any failure here leaves the photo and LiDAR fill ready for fusion."""
        if self._elapsed is None or self._work is None:
            return
        self._step = "model"
        try:
            self._seconds = {"model": round(self._elapsed.result(), 2)}
            import cv2

            # Each worker handles one photo. OpenCV must not also fan out per call.
            previous = cv2.getNumThreads()
            cv2.setNumThreads(1)
            try:
                with ThreadPoolExecutor(max(1, threads)) as pool:
                    self._fill(Path(self._work.name), 1.0 if measured is None else measured, pool)
            finally:
                cv2.setNumThreads(previous)
        except Exception as error:
            self._failed(self._step, error)
        finally:
            self.close()

    def _fill(self, directory: Path, scale: float, pool: ThreadPoolExecutor) -> None:
        import cv2

        start = time.monotonic()

        def step(name: str) -> None:
            nonlocal start
            now = time.monotonic()
            self._seconds[self._step] = round(now - start, 2)
            self._step, start = name, now

        self._step = "read"
        metres = 1.0 / scale
        paths = more_partners.maps(self.ctx.work_dir)
        by_name = {img.name: i for i, img in enumerate(self._images)}
        model = np.load(directory / "depth.npy", mmap_mode="r")
        if model.ndim != 3 or len(model) != len(self._images):
            raise ValueError("incomplete model depth")
        lidar = {}
        if self.ctx.has_input(fill_depth.LIDAR):
            poses = self.ctx.input("poses")
            cameras = {c.id: c for c in sfm._read_cameras(poses / "cameras.bin")}
            owner = {i.name: cameras[i.camera_id] for i in sfm._read_images(poses / "images.bin")}
            with np.load(self.ctx.input(fill_depth.LIDAR)) as planes:
                lidar = {key: planes[key] for key in planes if not key.startswith("~")}

        def read(path: Path) -> tuple[View, int]:
            dmap = fill_depth.read_dmap(path)
            i = by_name[dmap.name]
            image = self._images[i]
            pose = np.eye(4)
            pose[:3, :3], pose[:3, 3] = image.rotation.T, image.centre * metres
            k = _lens(dmap)
            k[:2] *= 0.5
            finished = pack(dmap.depth[::2, ::2] * metres)
            photo = finished.astype(np.float32) * STEP_M
            if dmap.confidence is not None:
                photo[dmap.confidence[::2, ::2] == fill_depth.CONFIDENCE] = 0
            stem = Path(dmap.name).stem
            extended = None
            if f"{stem}.depth" in lidar:
                depth, _ = fill_depth.sample(
                    dmap,
                    owner[dmap.name],
                    lidar[f"{stem}.depth"].astype(np.float32),
                    lidar[f"{stem}.confidence"],
                    reach=LIDAR_M,
                )
                extended = pack(depth[::2, ::2] * self.scales.get(path, scale) * metres)
            return View(k, pose, photo, finished, extended), i

        loaded = list(pool.map(read, paths))
        views = [v for v, _ in loaded]
        indices = range(len(views))
        lidar.clear()

        def vote(i: int) -> fill_depth.Bool:
            if views[i].finished.all():
                return np.zeros_like(views[i].photo[::2, ::2], bool)
            return good_depth(views, i)

        step("votes")
        good = list(pool.map(vote, indices))

        def fit(i: int) -> Packed:
            view, photo_index = loaded[i]
            wanted = view.finished == 0
            if not wanted.any() or not good[i].any():
                return np.zeros_like(view.finished)
            prior = cv2.resize(
                model[photo_index], view.photo.shape[::-1], interpolation=cv2.INTER_LINEAR
            )
            guess = guess_fit.fit(prior, view.photo, good[i], wanted)
            guess[guess > GUESS_M] = 0
            if view.lidar is not None:
                laser = guess_fit.fit(
                    view.lidar.astype(np.float32) * STEP_M, view.photo, good[i], wanted
                )
                guess = np.where(laser > 0, laser, guess)
            return pack(guess)

        step("fit")
        guesses = list(pool.map(fit, indices))

        def look(i: int) -> tuple[Packed, dict[str, int]]:
            return accepted(views, guesses, i)

        step("placeAndLook")
        kept = list(pool.map(look, indices))
        rejected: Counter[str] = Counter()
        for _, counts in kept:
            rejected.update(counts)

        def stage(i: int) -> tuple[int, int]:
            return _stage(paths[i], directory, kept[i][0], scale)

        step("stage")
        changes = list(pool.map(stage, indices))
        holes = sum(empty for empty, _ in changes)
        filled = sum(count for _, count in changes)
        step("write")
        _publish(paths, directory)
        step("report")
        report = {
            "photos": len(paths),
            "photosFilled": sum(count > 0 for _, count in changes),
            "filledShare": round(filled / holes, 4) if holes else 0.0,
            "rejected": rejected,
            "seconds": self._seconds,
        }
        self.ctx.log(f"guess fill: {json.dumps(report)}")
