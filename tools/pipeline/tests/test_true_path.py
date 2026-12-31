"""The phone's path put right from its LiDAR, on a room walked twice with a known error."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from test_true_scale import cast

import true_path

WIDTH, HEIGHT, FOCAL = 1920, 1440, 1325.0
FRAMES = 90


def walk(short: np.ndarray, noise: float = 0.003) -> tuple[list[dict[str, Any]], Any, np.ndarray]:
    """Two rounds of a room, each step recorded `short` times its length; LiDAR is true."""
    rng = np.random.default_rng(1)
    xs, ys = np.meshgrid(np.arange(128) + 0.5, np.arange(96) + 0.5)
    fine = FOCAL * 128 / WIDTH
    rays = np.dstack([(xs - 64) / fine, (ys - 48) / fine, np.ones_like(xs)])
    lidar, turns, centres = {}, [], []
    for n in range(FRAMES):
        t = 4 * np.pi * n / FRAMES
        centre = np.array([1.1 * np.cos(t), 0.2 * np.sin(1.5 * t), 0.9 * np.sin(t)])
        z = np.array([-np.cos(t + 0.6), 0.3 * np.sin(0.7 * t), -np.sin(t + 0.6)])
        z /= np.linalg.norm(z)
        x = np.cross(z, [0, 1, 0])
        x /= np.linalg.norm(x)
        rotation = np.array([x, np.cross(z, x), z])
        depth = cast(centre, rays @ rotation) * (1 + rng.normal(0, noise, (96, 128)))
        lidar[f"{n}.depth"] = depth.astype(np.float16)
        lidar[f"{n}.confidence"] = np.full((96, 128), 2, np.uint8)
        turns.append(rotation)
        centres.append(centre)
    true = np.array(centres)
    steps = np.diff(true, axis=0) * short[:, None]
    told = np.concatenate([true[:1], true[0] + np.cumsum(steps, 0)])
    records = []
    for n in range(FRAMES):
        pose = np.eye(4)
        # ARKit's camera looks down its own -z with y up.
        pose[:3, :3] = turns[n].T @ np.diag([1.0, -1.0, -1.0])
        pose[:3, 3] = told[n]
        records.append(
            {
                "transform": pose.ravel().tolist(),
                "timestamp": n * 0.4,
                "intrinsics": [FOCAL, 0.0, WIDTH / 2, 0.0, FOCAL, HEIGHT / 2, 0.0, 0.0, 1.0],
                "imageWidth": WIDTH,
                "imageHeight": HEIGHT,
            }
        )
    return records, lidar, true


def centres(records: list[dict[str, Any]]) -> np.ndarray:
    return np.array([np.reshape(r["transform"], (4, 4))[:3, 3] for r in records])


def halves(first: float, second: float) -> np.ndarray:
    return np.where(np.arange(FRAMES - 1) < FRAMES // 2, first, second)


@pytest.mark.parametrize("short", [(1 / 1.42, 1 / 1.11), (0.94, 0.94), (1.05, 0.9)])
def test_a_path_short_by_parts_is_put_right(short: tuple[float, float]) -> None:
    records, lidar, true = walk(halves(*short))
    wrong = np.linalg.norm(centres(records) - true, axis=1)

    fixed, report = true_path.correct(records, lidar, [str(n) for n in range(FRAMES)])

    off = np.linalg.norm(centres(fixed) - true, axis=1)
    assert report["corrected"], report
    assert np.median(off) < 0.015 and off.max() < 0.04 < wrong.max()


def test_a_good_path_stays_as_it_is() -> None:
    records, lidar, _ = walk(halves(1.0, 1.0))
    fixed, report = true_path.correct(records, lidar, [str(n) for n in range(FRAMES)])
    assert not report["corrected"] and fixed == records


def test_a_path_the_solve_can_put_right_itself_stays_as_it_is() -> None:
    records, lidar, _ = walk(halves(0.985, 0.985))
    fixed, report = true_path.correct(records, lidar, [str(n) for n in range(FRAMES)])
    assert report["movedM"]["most"] < true_path.LEAVE_M
    assert not report["corrected"] and fixed == records


def test_a_scan_without_lidar_stays_as_it_is() -> None:
    records, _, _ = walk(halves(0.7, 0.9))
    fixed, report = true_path.correct(records, {}, [str(n) for n in range(FRAMES)])
    assert fixed == records and report["reason"] == "too few frames with LiDAR"


def test_frames_between_the_measured_ones_move_with_them() -> None:
    records, lidar, true = walk(halves(0.7, 0.9))
    names = [str(n) if n % 2 == 0 or n == FRAMES - 1 else "none" for n in range(FRAMES)]
    fixed, report = true_path.correct(records, lidar, names)
    assert report["corrected"]
    assert np.linalg.norm(centres(fixed) - true, axis=1).max() < 0.05


def test_a_path_out_by_more_than_the_limits_is_refused() -> None:
    records, lidar, _ = walk(halves(0.5, 0.5))
    fixed, report = true_path.correct(records, lidar, [str(n) for n in range(FRAMES)])
    assert not report["corrected"] and fixed == records, report


def test_a_stretch_the_lidar_never_saw_keeps_the_phones_length() -> None:
    records, lidar, true = walk(halves(0.7, 1.0))
    # The second half is right; the last third has no usable depth.
    blind = range(60, FRAMES)
    for n in blind:
        lidar[f"{n}.confidence"][:] = 0
    fixed, report = true_path.correct(records, lidar, [str(n) for n in range(FRAMES)])
    assert report["corrected"] and report["measured"] < 0.8, report
    walked = [np.linalg.norm(np.diff(p[62:], axis=0), axis=1).sum() for p in (centres(fixed), true)]
    assert walked[0] == pytest.approx(walked[1], rel=0.01)


@pytest.mark.parametrize("apart", [0.0, 0.25, 0.7])
def test_a_room_standing_in_two_places_shows(apart: float) -> None:
    records, lidar, true = walk(halves(1.0, 1.0))
    looks = [
        true_path._look(r, lidar[f"{n}.depth"], lidar[f"{n}.confidence"])
        for n, r in enumerate(records)
    ]
    turns = np.array(
        [np.diag([1, -1, -1]) @ np.reshape(r["transform"], (4, 4))[:3, :3].T for r in records]
    )
    true[FRAMES // 2 :] += [apart, 0, apart / 2]
    fit = true_path.surfaces(looks, turns, true)
    assert (fit["within2cm"] > 0.85) if apart == 0 else (fit["within2cm"] < 0.7), fit
