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


async def test_guide_counts_only_published_depth_and_reports_holds_and_recovery() -> None:
    import json

    told = []

    class Room:
        @property
        def local_participant(self):
            return self

        async def publish_data(self, data: bytes, *, topic: str, **kwargs: object) -> None:
            if topic == "vision":
                assert kwargs == {"reliable": True, "destination_identities": ["sensor:bench"]}
                told.append(json.loads(data))

    async def failed(*args: object) -> bytes:
        raise RuntimeError("offline")

    b = Browser()
    b.camera.scanning = True
    vision = Vision(Room(), failed)  # type: ignore[arg-type]
    await vision.place("bench", b, keys(0, 11), reply())
    await vision.window("bench", b, keys(50_000, 14))
    await vision.place("bench", b, keys(100_000, 12), reply())
    await vision.place("bench", b, keys(110_000, 13), reply())
    await vision.place("bench", b, keys(120_000, 11), reply())
    assert told == [
        {"ready": True, "placed": n, "track": s}
        for n, s in (
            (STEP, "good"),
            (STEP, "lost"),
            (STEP, "lost"),
            (STEP, "lost"),
            (2 * STEP, "good"),
        )
    ]


def test_each_window_removes_roll_without_moving_its_pivot() -> None:
    from vision.track import Track

    track = Track()
    d = np.ones((5, 5))
    a = np.eye(4)
    b = np.eye(4)
    b[:3, 3] = [1, 0, 0]
    b[:2, :2] = [[0, -1], [1, 0]]
    track.add([0, 1], [a, b], [d, d], up=np.array([0.0, 1.0, 0.0]), metres=1.0)
    [(_, placed, _)] = track.add([1, 2], [a, a], [d, d], up=np.array([0.0, 1.0, 0.0]), metres=1.0)
    assert np.allclose(placed[:3, 3], [1, 0, 0])
    assert np.allclose(placed[:3, 1], [0, 1, 0])


def test_featureless_or_blurred_return_provides_no_anchor() -> None:
    from vision.relock import Features

    jpeg = cv2.imencode(".jpg", np.zeros((288, 518), np.uint8))[1].tobytes()
    assert Features.read(jpeg, np.ones((70, 126)), np.eye(3)) is None


async def test_a_return_can_match_the_start_before_a_turn() -> None:
    sink, b = Sink(), Browser()
    vision = Vision(sink, None)  # type: ignore[arg-type]
    first = keys(0, 11)
    first[0] = keys(0, 77)[0]
    await vision.place("bench", b, first, reply())
    resumed = keys(100_000, 12)
    resumed[0] = keys(100_000, 77)[0]
    await vision.place("bench", b, resumed, reply())
    assert np.allclose(sink.poses[100_000], sink.poses[0], atol=0.01)


async def test_return_with_consistent_shape_but_changed_metric_scale() -> None:
    sink, b = Sink(), Browser()
    vision = Vision(sink, None)  # type: ignore[arg-type]
    await vision.place("bench", b, keys(0, 11), reply())
    data = io.BytesIO()
    with np.load(io.BytesIO(reply())) as original:
        arrays = dict(original)
    arrays["metric"] *= 1.35
    np.savez(data, **arrays)
    await vision.place("bench", b, keys(100_000, 11), data.getvalue())
    assert 100_000 in sink.poses


async def test_turn_in_middle_of_window_cannot_carry_unrelated_pictures() -> None:
    sink, b = Sink(), Browser()
    vision = Vision(sink, None)  # type: ignore[arg-type]
    first = keys(0, 11)
    await vision.place("bench", b, first, reply())
    # One nominally shared view, then a sudden cut between the new pictures.
    next_keys = [first[-1], *keys(1700, 12)[:4]]
    data = io.BytesIO()
    with np.load(io.BytesIO(reply())) as original:
        arrays = dict(original)
    arrays["extrinsics"][2:, :, :3] @= np.diag([-1.0, 1.0, -1.0])
    np.savez(data, **arrays)
    await vision.place("bench", b, next_keys, data.getvalue())
    assert len(sink.poses) == STEP


def test_still_overlap_does_not_divide_by_zero_when_the_new_estimate_jitters() -> None:
    from vision.track import Track

    track = Track()
    a = np.eye(4)
    jitter = a.copy()
    jitter[0, 3] = 0.001
    d = np.ones((4, 4))
    track.add([1, 2], [a, a], [d, d], metres=2.0)
    [(_, _, z)] = track.add([1, 2, 3], [a, jitter, a], [d, d, d], metres=2.0)
    assert np.allclose(z, 2.0)
