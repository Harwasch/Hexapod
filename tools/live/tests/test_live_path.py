"""The phone's path put right during the scan, on a made-up room walked twice."""

from __future__ import annotations

import numpy as np
import pytest

from buildup.live_path import LivePath

LENS = np.array([88.0, 88.0, 64.0, 48.0])
FRAMES = 160
# Each box as its low and high corner; the first is the room itself, seen from inside.
BOXES = np.array(
    [
        [[-2.5, -1.3, -2.0], [2.5, 1.3, 2.0]],
        [[1.5, -1.3, -0.8], [2.5, -0.5, 0.8]],
        [[-2.5, -1.3, 1.2], [-1.2, 0.4, 2.0]],
        [[-0.3, -1.3, -2.0], [0.7, -0.6, -1.4]],
    ]
)


def cast(centre: np.ndarray, rays: np.ndarray) -> np.ndarray:
    """How many `rays` away the first surface is."""
    with np.errstate(divide="ignore"):
        ends = (BOXES[:, :, None, None] - centre) / rays
    near, far = ends.min(1).max(-1), ends.max(1).min(-1)
    hit = np.where((near < far) & (near > 0), near, np.inf)
    hit[0] = far[0]
    return np.asarray(hit.min(0))


def scan(  # type: ignore[no-untyped-def]
    short: np.ndarray, seed: int = 1, creep: float = 0.0, still: int = 0, wobble: float = 0.0
):
    """True places, the phone's shorter ones, its turns and its LiDAR; `creep`: how many
    degrees the phone's heading has gone wrong by the end. `still`: how many frames first
    cover only 20 cm; `wobble`: the share by which a whole LiDAR frame reads near or far."""
    rng = np.random.default_rng(seed)
    x, y = np.meshgrid(np.arange(128) + 0.5, np.arange(96) + 0.5)
    rays = np.dstack([(x - LENS[2]) / LENS[0], (y - LENS[3]) / LENS[1], np.ones_like(x)])
    true, turns, depths = [], [], []
    for n in range(FRAMES):
        t = 4 * np.pi * n / FRAMES
        if still:
            t = 0.25 * min(n / still, 1) + 4 * np.pi * max(n - still, 0) / FRAMES
        centre = np.array([1.0 * np.cos(t), 0.15 * np.sin(1.5 * t), 0.8 * np.sin(t)])
        centre += rng.normal(0, 0.003, 3) if still else 0
        z = np.array([-np.cos(t + 0.6), 0.3 * np.sin(0.7 * t), -np.sin(t + 0.6)])
        z /= np.linalg.norm(z)
        side = np.cross(z, [0.0, 1.0, 0.0])
        side /= np.linalg.norm(side)
        turn = np.column_stack([side, np.cross(z, side), z])
        depth = cast(centre, rays @ turn.T) * (1 + rng.normal(0, 0.004, x.shape))
        depth *= 1 + (rng.normal(0, wobble) if wobble else 0)
        # The phone is unsure of patches, not of single pixels.
        depth[np.kron(rng.random((12, 16)) < 0.2, np.ones((8, 8), bool))] = 0
        true.append(centre)
        turns.append(turn)
        depths.append(depth.astype(np.float32))
    places = np.array(true)
    steps = np.diff(places, axis=0) * short[:, None]
    for n, angle in enumerate(np.radians(np.linspace(0, creep, FRAMES))):
        wrong = np.array(
            [[np.cos(angle), 0, np.sin(angle)], [0, 1, 0], [-np.sin(angle), 0, np.cos(angle)]]
        )
        turns[n] = wrong @ turns[n]
        if n:
            steps[n - 1] = wrong @ steps[n - 1]
    told = np.concatenate([places[:1], places[0] + np.cumsum(steps, 0)])
    return places, told, turns, depths


def parts(*factors: float) -> np.ndarray:
    """One factor for each equal part of the scan."""
    return np.repeat(factors, -(-(FRAMES - 1) // len(factors)))[: FRAMES - 1]


def walked(told: np.ndarray, turns: list[np.ndarray], depths: list[np.ndarray]) -> np.ndarray:
    path = LivePath()
    return np.array(
        [path.add(d, LENS, t, c)[1] for d, t, c in zip(depths, turns, told, strict=True)]
    )


@pytest.mark.parametrize(
    "short",
    [(1 / 1.125, 1 / 1.137, 1 / 1.106, 1 / 1.053, 1 / 1.106), (1 / 1.27,), (0.9, 1.05)],
)
def test_a_short_path_is_put_right_while_scanning(short: tuple[float, ...]) -> None:
    true, told, turns, depths = scan(parts(*short))
    before = np.linalg.norm(told - true, axis=1)
    after = np.linalg.norm(walked(told, turns, depths) - true, axis=1)
    assert np.median(before) > 0.08
    assert np.median(after) < 0.02
    # Where the error itself changes at once, the correction needs a few frames to follow.
    assert np.percentile(after, 90) < 0.04
    assert after.max() < before.max() / 2


def test_a_good_path_is_left_alone() -> None:
    true, told, turns, depths = scan(parts(1.0))
    assert np.linalg.norm(walked(told, turns, depths) - true, axis=1).max() < 0.02


def test_without_lidar_the_phones_path_stays() -> None:
    _, told, turns, depths = scan(parts(0.8))
    blind = [np.zeros_like(d) for d in depths]
    assert np.allclose(walked(told, turns, blind), told)


def test_a_blank_wall_moves_nothing_along_itself() -> None:
    # One flat wall straight ahead says nothing about a step sideways.
    path = LivePath()
    wall = np.full((96, 128), 2.0, np.float32)
    for n in range(20):
        told = np.array([0.05 * n, 0.0, 0.0])
        assert np.allclose(path.add(wall, LENS, np.eye(3), told)[1], told, atol=0.002)


def test_a_pose_between_two_frames_goes_along() -> None:
    _, told, turns, depths = scan(parts(1 / 1.2))
    path = LivePath()
    for n in range(80):
        _, last = path.add(depths[n], LENS, turns[n], told[n])
    step = told[80] - told[79]
    _, between = path.place(turns[79], told[79] + step / 2)
    assert np.allclose(between - last, path.factor * path.swing @ step / 2)
    assert path.factor == pytest.approx(1.2, abs=0.03)


def test_a_creeping_heading_is_put_right_too() -> None:
    true, told, turns, depths = scan(parts(1 / 1.1), creep=2.0)
    path = LivePath()
    placed = [path.add(d, LENS, t, c) for d, t, c in zip(depths, turns, told, strict=True)]
    straight = scan(parts(1.0))[2]
    off = [
        np.degrees(np.arccos((np.trace(a.T @ b) - 1) / 2)) for (a, _), b in zip(placed, straight)
    ]
    assert max(off) < 0.5
    assert np.linalg.norm(np.array([c for _, c in placed]) - true, axis=1).max() < 0.03


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_nearly_still_start_does_not_sway_the_factor(seed: int) -> None:
    true, told, turns, depths = scan(parts(1 / 1.15), seed, still=60, wobble=0.006)
    path, factors, placed = LivePath(), [], []
    for d, t, c in zip(depths, turns, told, strict=True):
        placed.append(path.add(d, LENS, t, c)[1])
        factors.append(path.factor)
    assert 0.8 < min(factors[:60]) and max(factors[:60]) < 1.5
    assert abs(np.median(factors[100:]) - 1.15) < 0.04
    assert np.linalg.norm(np.array(placed) - true, axis=1).max() < 0.08
