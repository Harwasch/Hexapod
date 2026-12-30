"""Anonymous WorldVerse scene package and single-call Modal adapter."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation, Slerp  # type: ignore[import-untyped]

from draw.contract import (
    TARGET,
    Camera,
    ContextPhoto,
    DrawBundle,
    DrawError,
    Model,
    Picture,
    Render,
)
from vision.worker import modal_class

APP = "worldops-draw-worldverse"
_cancellations: set[asyncio.Task[None]] = set()
PATH_FRAMES = 4  # Anchor, two intermediate views and destination in one partial AR chunk.
MAX_PHOTOS = 16
TIMEOUT = 420
OVERHEAD_SECONDS = 5 + 10  # Estimated container startup plus the billed scaledown window.
USD_PER_SECOND = 0.001386 + 4 * 0.0000131 + 64 * 0.00000222


def _intrinsics(c: Camera) -> np.ndarray:
    return np.array([[c.fx, 0, c.cx], [0, c.fy, c.cy], [0, 0, 1]])


def _distance(c: Camera, target: Camera) -> float:
    """One metre per radian of shortest rotation. Ties keep bundle order."""
    relative = c.c2w[:3, :3].T @ target.c2w[:3, :3]
    return float(
        np.linalg.norm(c.c2w[:3, 3] - target.c2w[:3, 3])
        + Rotation.from_matrix(relative).magnitude()
    )


def camera_path(start: Camera, end: Camera) -> list[Camera]:
    rotations = Rotation.from_matrix([start.c2w[:3, :3], end.c2w[:3, :3]])
    slerp = Slerp([0, 1], rotations)
    path = [start]
    for t in np.linspace(0, 1, PATH_FRAMES)[1:-1]:
        pose = np.eye(4)
        pose[:3, :3] = slerp(t).as_matrix()
        pose[:3, 3] = (1 - t) * start.c2w[:3, 3] + t * end.c2w[:3, 3]
        k = (1 - t) * _intrinsics(start) + t * _intrinsics(end)
        path.append(Camera(*TARGET, k[0, 0], k[1, 1], k[0, 2], k[1, 2], pose))
    return [*path, end]


def _cameras(cameras: list[Camera]) -> tuple[np.ndarray, np.ndarray]:
    poses = np.array([c.c2w for c in cameras], np.float32)
    intrinsics = np.array([_intrinsics(c) for c in cameras], np.float32)
    # Check the actual wire precision. Upstream is stricter than Camera for rotations.
    r = poses[:, :3, :3].astype(float)
    if not (
        np.isfinite(poses).all()
        and np.isfinite(intrinsics).all()
        and (intrinsics[:, [0, 1], [0, 1]] > 0).all()
        and np.allclose(r.transpose(0, 2, 1) @ r, np.eye(3), rtol=0, atol=1e-6)
        and np.allclose(np.linalg.det(r), 1, rtol=0, atol=1e-6)
    ):
        raise DrawError("invalid_bundle", billed=False)
    return poses, intrinsics


def _npy(array: np.ndarray) -> bytes:
    data = io.BytesIO()
    np.save(data, array, allow_pickle=False)
    return data.getvalue()


def _slope(inverse_depth: np.ndarray, axis: int) -> np.ndarray:
    """Limit the local slope to the smaller agreeing one-sided difference (minmod)."""
    a = np.moveaxis(inverse_depth, axis, 0)
    delta = np.diff(a, axis=0)
    left, right = delta[:-1], delta[1:]
    slope = np.zeros_like(a)
    continuous = (a[:-2] > 0) & (a[2:] > 0) & (left * right > 0)
    slope[1:-1] = np.where(continuous, np.where(abs(left) < abs(right), left, right), 0)
    return np.moveaxis(slope, 0, axis)


def _splat(photo: ContextPhoto, camera: Camera, z: np.ndarray, rgb: np.ndarray) -> None:
    # Project (u, v, 1, 1/depth). Inverse depth is affine over a plane.
    relative = np.linalg.inv(camera.c2w) @ photo.camera.c2w
    projection = _intrinsics(camera) @ relative[:3]
    projection[:, :3] = projection[:, :3] @ np.linalg.inv(_intrinsics(photo.camera))
    x, y, w = projection.astype(np.float32)
    depth = photo.depth
    inv = np.divide(1, depth, out=np.zeros_like(depth), where=depth > 0)
    du, dv = _slope(inv, 1), _slope(inv, 0)
    v = np.arange(photo.camera.height, dtype=np.float32)[:, None]
    u = np.arange(photo.camera.width, dtype=np.float32)[None, :]

    def project(row: np.ndarray, i: float, j: float, d: np.ndarray) -> np.ndarray:
        return row[0] * (u + i) + row[1] * (v + j) + row[2] + row[3] * d

    # Splat the centre and cover its projected footprint. Evaluate the corners
    # on the source grid so adjacent pixels share boundaries even at high zoom.
    scale = project(w, 0.5, 0.5, inv)
    distance = depth * scale
    scale[distance <= 0] = 1
    left = np.floor(project(x, 0.5, 0.5, inv) / scale)
    top = np.floor(project(y, 0.5, 0.5, inv) / scale)
    right, bottom = left + 1, top + 1
    for i, j in ((0, 0), (1, 0), (0, 1), (1, 1)):
        corner = inv + (i - 0.5) * du + (j - 0.5) * dv
        scale = project(w, i, j, corner)
        # Ignore corners behind the camera when extending the centre sample.
        scale[scale <= 0] = np.nan
        px = np.ceil(project(x, i, j, corner) / scale - 0.5)
        py = np.ceil(project(y, i, j, corner) / scale - 0.5)
        left, right = np.fmin(left, px), np.fmax(right, px)
        top, bottom = np.fmin(top, py), np.fmax(bottom, py)

    left, right = (a.clip(0, camera.width).astype(np.int32) for a in (left, right))
    top, bottom = (a.clip(0, camera.height).astype(np.int32) for a in (top, bottom))
    width = right - left
    count = np.where(distance > 0, width * (bottom - top), 0)
    # Bound the expanded footprints to one target image per batch.
    end = count.cumsum()
    for start in range(0, end[-1], z.size):
        offset = np.arange(start, min(start + z.size, end[-1]))
        source = np.searchsorted(end, offset, side="right")
        offset -= end[source] - count.ravel()[source]
        dy, dx = np.divmod(offset, width.ravel()[source])
        index = (top.ravel()[source] + dy) * camera.width + left.ravel()[source] + dx
        d = distance.ravel()[source]
        np.minimum.at(z, index, d)
        front = d == z[index]
        rgb[index[front]] = photo.rgb.reshape(-1, 3)[source[front]]


def _live_guide(photos: list[ContextPhoto], camera: Camera) -> Render:
    shape = (camera.height, camera.width)
    z = np.full(shape, np.inf, np.float32)
    rgb = np.zeros((*shape, 3), np.uint8)
    for photo in photos:
        _splat(photo, camera, z.ravel(), rgb.reshape(-1, 3))
    z[np.isinf(z)] = 0
    return Render(rgb, z, (z > 0).astype(np.float32))


def package(bundle: DrawBundle) -> dict[str, bytes]:
    """Only fresh image headers, pinholes and rendered arrays cross the boundary."""
    if len(bundle.photos) > MAX_PHOTOS:
        raise DrawError("over_limit", billed=False)
    live = [p for p in bundle.photos if p.source == "live"]
    if not live and bundle.mesh is None:
        raise DrawError("no_guide", billed=False)
    bundle.validate()
    refs = [p.camera for p in bundle.photos]
    anchors = (i for i, p in enumerate(bundle.photos) if not live or p.source == "live")
    first = min(anchors, key=lambda i: _distance(refs[i], bundle.target))
    path = camera_path(refs[first], bundle.target)
    rp, rk = _cameras(refs)
    tp, tk = _cameras(path)
    cameras = io.BytesIO()
    np.savez(
        cameras,
        reference_poses=rp,
        reference_intrinsics=rk,
        target_poses=tp,
        target_intrinsics=tk,
    )
    width, height = TARGET
    meta = {
        "width": width,
        "height": height,
        "units": "meters",
        "prompt": "",
        "first_frame": f"reference/{first:03}.png",
    }
    files = {"meta.json": json.dumps(meta).encode(), "cameras.npz": cameras.getvalue()}
    for i, photo in enumerate(bundle.photos):
        data = io.BytesIO()
        Image.fromarray(photo.rgb).save(data, "PNG")
        files[f"reference/{i:03}.png"] = data.getvalue()

    shape = (len(path), height, width)
    guide = np.empty((*shape, 5), np.float32)
    for frame, camera in zip(guide, path, strict=True):
        render = _live_guide(live, camera) if live else bundle.render(camera)
        frame[..., :3] = render.rgb.astype(np.float32) / 255
        frame[..., 3] = render.depth
        frame[..., 4] = render.opacity
    files["rendering.npy"] = _npy(guide)
    files["mask.npy"] = _npy(np.zeros((*shape, 1), np.uint8))
    return files


async def _request(files: dict[str, bytes]) -> Any:
    try:
        import modal

        remote = await modal_class(os.getenv("WORLDVERSE_APP", APP), "WorldVerse")
    except Exception:  # noqa: BLE001 - no provider details in errors
        raise DrawError("unavailable", billed=False) from None

    # Don't lose the cancellation handle if the caller stops during the upload.
    async def spawn() -> Any:
        return await remote.draw.spawn.aio(files)

    pending = asyncio.create_task(spawn())

    async def cancel() -> None:
        with suppress(Exception):
            handle = await pending
            await handle.cancel.aio()

    call = None
    try:
        call = await asyncio.shield(pending)
        return await call.get.aio(timeout=TIMEOUT)
    except asyncio.CancelledError:
        # The job deadline also bounds uploads. Keep the handle alive for late cancellation.
        cleanup = asyncio.create_task(cancel())
        _cancellations.add(cleanup)
        cleanup.add_done_callback(_cancellations.discard)
        raise
    except (TimeoutError, modal.exception.TimeoutError):
        await cancel()
        raise DrawError("timeout", billed=True) from None
    except (
        modal.exception.AuthError,
        modal.exception.NotFoundError,
        modal.exception.PermissionDeniedError,
    ):
        # from_name resolves lazily at spawn. Poll failures can still be billed.
        if call is None:
            raise DrawError("unavailable", billed=False) from None
        raise DrawError("provider_error", billed=True) from None
    except Exception:  # noqa: BLE001 - remote exceptions can be arbitrary
        # Submission is ambiguous. Never retry a paid call.
        raise DrawError("provider_error", billed=True) from None


class WorldVerse:
    name: Model = "worldverse"
    max_photos = MAX_PHOTOS

    def __init__(self, job_id: UUID | str, deadline: datetime):
        if not str(job_id).strip() or deadline.utcoffset() is None:
            raise ValueError("expected a job ID and aware deadline")
        self._deadline = deadline

    def estimate_usd(self, bundle: DrawBundle) -> float:
        return (TIMEOUT + OVERHEAD_SECONDS) * USD_PER_SECOND

    async def draw(self, bundle: DrawBundle) -> Picture:
        remaining = (self._deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise DrawError("timeout", billed=False)
        submitting = False
        try:
            async with asyncio.timeout(remaining):
                files = await asyncio.to_thread(package, bundle)
                if datetime.now(UTC) >= self._deadline:
                    raise TimeoutError
                submitting = True
                result = await _request(files)
        except TimeoutError:
            raise DrawError("timeout", billed=submitting) from None
        except DrawError:
            raise
        except ValueError:
            raise DrawError("invalid_bundle", billed=False) from None
        except Exception:  # noqa: BLE001 - keep renderer failures local
            raise DrawError("internal", billed=submitting) from None

        try:
            data, seconds, version = result
            if (
                not isinstance(version, str)
                or not data.startswith(b"\x89PNG\r\n\x1a\n")
                or seconds > TIMEOUT
            ):
                raise ValueError
            return Picture(
                data, *TARGET, seconds, (seconds + OVERHEAD_SECONDS) * USD_PER_SECOND, version
            )
        except Exception:  # noqa: BLE001 - normalize all decoder errors
            raise DrawError("invalid_output", billed=True) from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Draw one private saved bundle on a test app")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not os.getenv("WORLDVERSE_APP", "").startswith(APP + "-test-"):
        parser.error("set WORLDVERSE_APP to a test deployment")
    picture = asyncio.run(
        WorldVerse(uuid4(), datetime.now(UTC) + timedelta(seconds=TIMEOUT)).draw(
            DrawBundle.load(args.bundle)
        )
    )
    args.output.write_bytes(picture.data)
    print(f"{picture.model_version} {picture.seconds:.2f}s ${picture.cost_usd:.6f}")
