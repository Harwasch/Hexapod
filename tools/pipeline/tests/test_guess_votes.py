"""Compare the shortcuts with counting every pixel and projecting into every camera."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from guess_votes import STEP_M, Packed, View, _possible, accepted, good_depth, pack


def plain_votes(views: list[View]) -> Any:
    source = views[0]
    y, x = np.nonzero(source.photo)
    points = source.points(y, x, source.photo[y, x])
    sample = points[:: max(1, len(points) // 400)]
    ranked = sorted(views[1:], key=lambda v: -len(v.project(sample, 1e-6)[0]))
    counts = np.zeros((len(points), 70), np.int32)
    for view in ranked[:60]:
        if len(view.project(sample, 1e-6)[0]) < 0.05 * len(sample):
            continue
        at, pixels, z = view.project(points, 1e-6)
        depth = view.photo.ravel()[pixels]
        for i, d, offset in zip(at, depth, depth - z, strict=True):
            if d > 0 and -0.1 <= offset < 0.6:
                counts[i, min(int((offset + 0.1) / 0.01), 69)] += 1
    pairs = counts[:, :-1] + counts[:, 1:]
    agree = pairs[:, 9] + 1
    pairs[:, 8:11] = 0
    out = np.zeros_like(source.photo, bool)
    out[y, x] = agree > pairs.max(1)
    return out[::2, ::2]


def plain_look(views: list[View], guesses: list[Packed]) -> Packed:
    out = guesses[0].copy()
    for y, x in zip(*np.nonzero(out), strict=True):
        point = views[0].points(np.array([y]), np.array([x]), np.array([out[y, x] * STEP_M]))
        near = past = beyond = agree = farther = laser = 0
        for other, guess in zip(views[1:], guesses[1:], strict=True):
            _, pixels, depth = other.project(point, 0.1)
            if not len(pixels):
                continue
            pixel, z = pixels[0], depth[0]
            finished = other.finished.flat[pixel] * STEP_M
            both = finished or guess.flat[pixel] * STEP_M
            near += int(finished > 0 and abs(finished - z) < max(0.10, 0.01 * z))
            past += int(finished > z + 0.15)
            beyond += int(finished > z + 0.05)
            agree += int(abs(both - z) < 0.03)
            farther += int(both > z + max(0.05, 0.02 * z))
            if other.lidar is not None:
                laser += int(other.lidar.flat[pixel] * STEP_M > z + max(0.08, 0.03 * z))
        if near >= 3 or past >= 2 or beyond >= 2 or agree <= 2 * farther or laser:
            out[y, x] = 0
    return out


def test_sparse_votes_equal_the_full_grid_with_the_same_voters() -> None:
    rng = np.random.default_rng(5)
    views = []
    for i in range(72):
        pose = np.eye(4)
        if i:
            pose[:2, 3] = rng.uniform(-1.5, 1.5, 2)
        shape = (33, 39)
        k = np.array([[29.0, 0, 19], [0, 29, 16], [0, 0, 1]])
        photo = rng.choice([0, 2, 2.005, 2.04, 2.046, 2.08], size=shape).astype(np.float32)
        views.append(View(k, pose, photo, pack(photo), None))
    expected = plain_votes(views)
    assert expected.any() and (views[0].photo[::2, ::2].astype(bool) & ~expected).any()
    np.testing.assert_array_equal(good_depth(views, 0), expected)


def test_culling_and_combined_checks_equal_all_pairs() -> None:
    rng = np.random.default_rng(42)
    views, guesses = [], []
    k = np.array([[12.0, 0, 7], [0, 12, 5], [0, 0, 1]])
    for i, angle in enumerate([0.0, 0.0, 0.05, -0.12, 0.2, 1.4, 2.0, 3.0, 4.0]):
        pose = np.eye(4)
        c, s = np.cos(angle), np.sin(angle)
        pose[:3, :3] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
        pose[0, 3] = 0.02 * i
        shape = (11, 15)
        photo = rng.choice([0, 0, 2, 2.2, 1.9], size=shape).astype(np.float32)
        guess = np.full(shape, 2, np.float32)
        if not i:
            photo.fill(0)
        guess[photo > 0] = 0
        lidar = pack(photo) if i == 2 else None
        views.append(View(k, pose, photo, pack(photo), lidar))
        guesses.append(pack(guess))
    y, x = np.nonzero(guesses[0])
    points = views[0].points(y, x, guesses[0][y, x] * STEP_M)
    possible = _possible(views, points)
    assert possible.any() and not possible.all()
    for view, may_see in zip(views, possible, strict=True):
        if not may_see:
            assert not len(view.project(points, 0.1)[0])
    expected = plain_look(views, guesses)
    assert expected.any() and not expected.all()
    np.testing.assert_array_equal(accepted(views, guesses, 0)[0], expected)


@pytest.mark.parametrize(
    ("finished", "guessed", "reason"),
    [
        ([2, 2, 2], [], "already"),
        ([2.06, 2.06], [2] * 5, "finishedPast"),
        ([], [2, 2, 2.1], "tooLittleAgreement"),
        ([], [2, 2, 2, 2.1], None),
        ([], [2] * 256, None),
    ],
)
def test_only_supported_depth_survives(
    finished: list[float], guessed: list[float], reason: str | None
) -> None:
    views, guesses = [], []
    for photo, guess in [(0, 2), *((d, 0) for d in finished), *((0, d) for d in guessed)]:
        plane = np.array([[photo]], np.float32)
        views.append(View(np.eye(3), np.eye(4), plane, pack(plane), None))
        guesses.append(pack(np.array([[guess]], np.float32)))
    kept, rejected = accepted(views, guesses, 0)
    assert bool(kept[0, 0]) == (reason is None)
    if reason:
        assert rejected[reason] == 1
