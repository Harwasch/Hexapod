"""Surface and photos on one corrected path."""

from __future__ import annotations

import json

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.shape import Shapes
from buildup.track import FLIP, KEPT, Mark, Track
from tests.test_live_path import FRAMES, LENS, scan
from tests.test_shape import camera, depth, pose, shapes

K = LENS / [128, 96, 128, 96]
STEP = 200


def poses(places: np.ndarray, turns: list[np.ndarray]) -> list[np.ndarray]:
    return [
        np.concatenate((c, Rotation.from_matrix(t @ FLIP).as_quat()))
        for c, t in zip(places, turns, strict=True)
    ]


def test_photos_between_depths_stand_on_the_surface_s_path() -> None:
    true, told, turns, depths = scan(np.linspace(0.86, 0.95, FRAMES - 1))
    cameras, track = poses(told, turns), Track()
    # Every other frame has LiDAR. The rest are photos, asked for once the next depth is in.
    for n in range(0, FRAMES, 2):
        track.add(n * STEP, cameras[n], K, (1000 * depths[n]).round().astype(np.uint16))
    photos = range(1, FRAMES - 1, 2)
    off = [np.linalg.norm(track.place(n * STEP, cameras[n])[:3] - true[n]) for n in photos]
    assert np.linalg.norm(told - true, axis=1).max() > 0.12
    assert max(off) < 0.03


def test_a_pose_in_step_with_a_depth_gets_that_depth_s_place() -> None:
    _, told, turns, depths = scan(np.full(FRAMES - 1, 0.9))
    cameras, track = poses(told, turns), Track()
    for n in range(20):
        placed = track.add(n * STEP, cameras[n], K, (1000 * depths[n]).round().astype(np.uint16))
        np.testing.assert_allclose(placed, track.place(n * STEP, cameras[n]))
        np.testing.assert_allclose(placed[:3], track.path.centre, atol=1e-9)


def test_without_lidar_the_path_stays_as_told() -> None:
    told = np.array([1.0, 2, 3, 0, 0, 0, 1])
    np.testing.assert_array_equal(Track().place(1000, told), told)
    s: Shapes = shapes()[0]
    np.testing.assert_array_equal(s.place("browser", 1000, told), told)


def test_history_is_bounded() -> None:
    track, flat = Track(), np.full((60, 80), 900, np.uint16)
    for n in range(KEPT + 5):
        track.add(n * STEP, np.array([0, 0, 0, 0, 0, 0, 1.0]), np.array([1, 1, 0.5, 0.5]), flat)
    assert len(track.marks) == KEPT


async def test_the_surface_is_built_on_the_corrected_path() -> None:
    s, volume, _ = shapes()
    cam = camera()
    pose(cam, 1000)
    s.depth("phone", cam, depth(1000))
    await s.step("phone", cam)
    subject = s.subjects["phone"]
    subject.track.path.sum = 1.1 * subject.track.path.evidence
    pose(cam, 1200, 1)
    s.depth("phone", cam, depth(1200))
    await s.step("phone", cam)
    fused = volume.frames[-1][0]
    np.testing.assert_allclose(fused, s.place("phone", 1200, np.array([1, 0, 0, 0, 0, 0, 1.0])))
    assert fused[0] > 1.005


def test_a_mark_reads_the_same_on_the_website() -> None:
    """The same numbers as apps/web/src/scene/path.test.ts."""
    turn = Rotation.from_rotvec([0, np.pi / 2, 0])
    mark = Mark(5, np.array([1.0, 0, 0]), np.array([2.0, 0, 1]), turn.as_matrix(), 1.1)
    np.testing.assert_allclose(mark.place(np.array([2, 0.5, 0])), [2, 0.55, -0.1], atol=1e-9)
    sensor, read = Mark.read(mark.message("a"))
    assert (sensor, read.ms, read.factor) == ("a", 5, 1.1)
    np.testing.assert_allclose(read.place(np.array([2, 0.5, 0])), [2, 0.55, -0.1], atol=1e-5)
    told = json.loads(mark.message("a"))
    np.testing.assert_allclose(told.pop("swing"), [0, 0.5**0.5, 0, 0.5**0.5], atol=1e-6)
    assert told == {"sensor": "a", "ms": 5, "told": [1, 0, 0], "centre": [2, 0, 1], "factor": 1.1}


async def test_viewers_hear_of_each_correction() -> None:
    s, _, _ = shapes()
    heard: list[dict] = []

    async def tell(data: bytes) -> None:
        heard.append(json.loads(data))

    s.tell = tell
    cam = camera()
    for stamp in (1000, 1200):
        pose(cam, stamp)
        s.depth("phone", cam, depth(stamp))
        await s.step("phone", cam)
        await s.step("phone", cam)  # Nothing new, nothing told.
    assert [m["ms"] for m in heard] == [1000, 1200]
