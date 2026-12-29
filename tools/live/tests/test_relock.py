"""A browser must never silently change its world coordinate frame."""

import io

import cv2
import numpy as np

from vision.bench import Sink
from vision.track import CV_TO_GL
from vision.worker import STEP, Browser, Key, Vision


def reply() -> bytes:
    cameras = np.repeat(CV_TO_GL[None, :3], STEP, axis=0)
    cameras[:, 0, 3] = -np.arange(STEP) * 0.05
    k = np.array([[95, 0, 63], [0, 95, 35], [0, 0, 1.0]])
    data = io.BytesIO()
    z = np.full((STEP, 70, 126), 2.0, np.float32)
    np.savez(data, depth=z, metric=z, intrinsics=np.repeat(k[None], STEP, 0), extrinsics=cameras)
    return data.getvalue()


def keys(start: int, seed: int) -> list[Key]:
    rgb = np.random.default_rng(seed).integers(0, 255, (288, 518, 3), dtype=np.uint8)
    jpg = cv2.imencode(".jpg", rgb)[1].tobytes()
    return [Key(start + i * 340, jpg, False, np.array([0.0, 1.0, 0.0])) for i in range(STEP)]


async def test_no_overwrite_at_origin_after_lost_overlap_and_no_visual_match() -> None:
    sink, b = Sink(), Browser()
    vision = Vision(sink, None)  # type: ignore[arg-type]
    await vision.place("bench", b, keys(0, 11), reply())
    old = dict(sink.full)
    assert len(old) == STEP
    await vision.place("bench", b, keys(100_000, 12), reply())
    await vision.place("bench", b, keys(110_000, 13), reply())
    assert sink.full == old
    assert set(b.track.cameras) == set(old)


async def test_recognized_return_reuses_prior_pose_instead_of_starting_again() -> None:
    sink, b = Sink(), Browser()
    vision = Vision(sink, None)  # type: ignore[arg-type]
    first = keys(0, 11)
    first[-1] = keys(first[-1].ms, 55)[0]
    await vision.place("bench", b, first, reply())
    resumed = keys(100_000, 12)
    resumed[0] = keys(100_000, 55)[0]
    await vision.place("bench", b, resumed, reply())
    assert np.allclose(sink.poses[100_000], sink.poses[first[-1].ms], atol=0.01)


def test_stale_tail_cannot_fake_overlap_after_gpu_outage() -> None:
    b = Browser()
    b.tail = keys(0, 11)[-3:]
    b.pending.extend(keys(180_000, 12))
    window = b.next_window()
    assert window is not None and window[0].ms == 180_000
