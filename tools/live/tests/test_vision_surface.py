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
