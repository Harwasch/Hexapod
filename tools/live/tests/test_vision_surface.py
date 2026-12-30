import numpy as np
import pytest

from buildup.geometry import Frame
from vision.bench import gravity_up
from vision.surface import browser_lens, clockwise, distances, rotated_lens, samples, voxels
from vision.track import pose7


def test_clockwise_preserves_world_rays_and_turns_gravity() -> None:
    k = [0.7, 1.2, 0.45, 0.53]
    d = np.array([[1000, 1200, 1300], [1400, 1700, 1800]], np.uint16)

    def points(pose: np.ndarray, lens: list[float], depth: np.ndarray) -> np.ndarray:
        f = Frame("s", 0, np.array(pose7(pose)), np.array(lens), depth, np.empty(0))
        return samples(f, False).reshape(*depth.shape, 3)

    portrait = clockwise(np.eye(4))
    assert np.allclose(
        points(portrait, rotated_lens(k), np.rot90(d, -1)), np.rot90(points(np.eye(4), k, d), -1)
    )
    assert np.allclose(gravity_up(portrait), [1, 0, 0])
    assert np.allclose(browser_lens(540, 960), rotated_lens(browser_lens(960, 540).tolist()))


def test_isolated_depth_and_long_triangles_are_invisible() -> None:
    f = Frame(
        "s",
        1,
        np.array(pose7(np.eye(4))),
        np.ones(4),
        np.array([[1000, 1000], [1000, 2000]]),
        np.zeros((2, 2, 3)),
    )
    assert len(samples(f, True)) == 3
    f.depth[0, 1] = 0
    assert len(samples(f, True)) == 0


def test_two_way_distances_count_repeated_surfaces_once() -> None:
    ref = np.array([[0.0, 0, 0], [1.0, 0, 0]])
    measured = voxels(np.array([[0.0, 0, 0.05], [0.0, 0, 0.051], [1.0, 0, 0.15]]))
    assert distances(measured, ref) == pytest.approx(
        {"p50_cm": 10, "p90_cm": 14, "covered_pct": 50}
    )


def test_upright_crop_keeps_original_rays_and_camera_axes() -> None:
    from vision.surface import cropped_lens, upright_crop

    k = [0.68, 1.21, 0.503, 0.506]
    rgb = np.zeros((540, 960, 3), np.uint8)
    rgb[:, :, 0] = np.arange(960) % 256
    np.testing.assert_array_equal(upright_crop(rgb), rgb[:, 328:632])
    lens = cropped_lens(k, 960, 540)
    assert lens == pytest.approx([k[0] * 960 / 304, k[1], (960 * k[2] - 328) / 304, k[3]])
    # The 304 RGB columns contain 82 LiDAR pixel centres. No interpolated depths.
    depth = np.full((144, 256), 1500, np.uint16)
    depth[:, 87] = 2000
    cropped = upright_crop(depth)
    assert cropped.shape == (144, 82)
    assert np.all(cropped[:, 0] == 2000)
    pose = np.array(pose7(np.eye(4)))
    original = Frame("s", 1, pose, np.array(k), depth, np.empty(0))
    narrow = Frame("s", 1, pose, np.array(cropped_lens(k, 256, 144)), cropped, np.empty(0))
    np.testing.assert_allclose(
        samples(narrow, False).reshape(144, 82, 3),
        samples(original, False).reshape(144, 256, 3)[:, 87:169],
        atol=1e-12,
    )


async def test_upright_bench_crops_model_images_and_preserves_gravity(
    tmp_path, monkeypatch
) -> None:
    import io
    import json

    import cv2

    from vision.bench import bench
    from vision.worker import KEY_MS, MODEL_SIDE, STEP, Vision

    truth = {}
    frame = np.zeros((160, 320, 3), np.uint8)
    frame[:80, 115:205] = 255
    for i in range(STEP):
        stamp = (i + 1) * KEY_MS
        truth[stamp] = np.eye(4).ravel().tolist()
        assert cv2.imwrite(str(tmp_path / f"{stamp}.jpg"), frame)
    (tmp_path / "truth.json").write_text(json.dumps(truth))
    seen = []

    async def remote(images, metric):
        result = io.BytesIO()
        np.savez(result)
        return result.getvalue()

    async def inspect(self, sid, browser, keys, result):
        for key in keys:
            image = cv2.imdecode(np.frombuffer(key.jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
            assert key.portrait and image.shape == (MODEL_SIDE, round(MODEL_SIDE * 9 / 16))
            assert image[10].min() > 240 and image[-10].max() < 10
            np.testing.assert_allclose(key.up, [0, 1, 0])
            seen.append(key.ms)

    monkeypatch.setattr(Vision, "place", inspect)
    await bench(tmp_path, remote, 1, paced=False, upright=True, gap=(8, 16))
    assert seen == list(truth)
