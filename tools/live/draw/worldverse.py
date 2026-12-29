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

from draw.contract import TARGET, Camera, DrawBundle, DrawError, Model, Picture
from vision.worker import modal_class

APP = "worldops-draw-worldverse"
_cancellations: set[asyncio.Task[None]] = set()
PATH_FRAMES = 4  # Anchor, two intermediate views and destination in one partial AR chunk.
MAX_PHOTOS = 4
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


def package(bundle: DrawBundle) -> dict[str, bytes]:
    """Only fresh image headers, pinholes and rendered arrays cross the boundary."""
    if len(bundle.photos) > MAX_PHOTOS:
        raise DrawError("over_limit", billed=False)
    if bundle.mesh is None:
        raise DrawError("no_guide", billed=False)
    bundle.validate()
    refs = [p.camera for p in bundle.photos]
    first = min(range(len(refs)), key=lambda i: _distance(refs[i], bundle.target))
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
        render = bundle.render(camera)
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
