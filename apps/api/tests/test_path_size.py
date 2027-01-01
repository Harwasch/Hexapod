"""A scan whose recorded path is the wrong size, on a made-up room with known answers."""

import base64
import math
import time
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from app.services import path_size, place_check
from app.services import place_graph as graph
from app.services.relocalize import (
    Array,
    PhotoPair,
    View,
    agree,
    apply,
    fit_points,
    rigid,
)
from tests.test_places import observation

PLACE = graph.planar(2.0, 0.1, -1.0, 0.9)
Rate = Callable[[Array], Array]
EVEN: Rate = lambda t: 1.12 + 0 * t  # noqa: E731
HALVES: Rate = lambda t: np.where(t < 0.5, 1.42, 1.11)  # noqa: E731


def scans(rate: Rate, seed: int = 0, size: float = 1.0) -> tuple[list[View], list[View], Any]:
    """Two walks round one room. The first one's steps are recorded `rate` too short."""
    rng = np.random.default_rng(seed)
    room = np.array([5, 2.5, 4]) * size
    points = rng.random((6000, 3)) * room
    wall = rng.integers(0, 5, len(points))
    for k, (axis, at) in enumerate(((0, 0), (0, 1), (2, 0), (2, 1), (1, 0))):
        points[wall == k, axis] = at * room[axis]
    out, seen = [], []
    for new in (True, False):
        t = np.linspace(0, 1, 16)
        angle = 2 * np.pi * t + rng.uniform(0, 0.3)
        true = np.column_stack((np.cos(angle), np.zeros(16), np.sin(angle))) * [1.3, 0, 0.9]
        true = true * size + room * [0.5, 0.6, 0.5]
        steps = np.diff(true, axis=0) / (rate(t[1:])[:, None] if new else 1)
        path = np.r_[true[:1], true[:1] + np.cumsum(steps, axis=0)]
        views = []
        for k in range(16):
            ahead = np.array([np.cos(angle[k]), -0.15, np.sin(angle[k])])
            ray = points - true[k]
            ids = np.nonzero(ray @ ahead > 0.8 * np.linalg.norm(ray, axis=1))[0]
            ids = rng.choice(ids, min(len(ids), 200), replace=False)
            # Depth is in true metres; only where the photo stood is wrong.
            xyz = path[k] + ray[ids] + rng.normal(0, 0.004, (len(ids), 3))
            if new:
                xyz = apply(np.linalg.inv(PLACE), xyz)
            at = apply(np.linalg.inv(PLACE), path[k : k + 1])[0] if new else path[k]
            pose = [*at.tolist(), 0.0, 0.0, 0.0, 1.0]
            views.append(View(pose, b"", xyz, np.empty((0, 128)), xyz))
            seen.append(ids)
        out.append(views)
    return out[0], out[1], (seen[:16], seen[16:])


def solved(live: list[View], base: list[View], seen: Any) -> list[PhotoPair]:
    found: list[PhotoPair] = []
    for j, a in enumerate(live):
        for i, b in enumerate(base):
            _, x, y = np.intersect1d(seen[0][j], seen[1][i], return_indices=True)
            fit = fit_points(a.xyz[x], b.xyz[y]) if len(x) >= 15 else None
            if fit and fit.stats["inliers"] >= 15 and fit.stats["tiltDeg"] < 5:
                found.append((j, i, fit, a.xyz[x], b.xyz[y]))
    return found


@pytest.mark.parametrize(("rate", "high"), [(EVEN, 1.12), (HALVES, 1.42)])
def test_photo_pairs_that_slide_along_the_path_still_name_one_place(
    rate: Rate, high: float
) -> None:
    live, base, seen = scans(rate)
    result = path_size.fit(live, base, solved(live, base, seen))
    assert result
    fit, ours, _ = result
    assert fit.stats["mine"] == 16 and fit.stats["rival"] == 0
    assert fit.stats["sizeHigh"] == pytest.approx(high, abs=0.04)
    # Straightened, every photo stands where it was taken: the scans' own walks agree again.
    _, truth, _ = scans(rate)
    assert len(truth) == len(base)
    turn = np.degrees(np.arctan2(fit.transform[0, 2], fit.transform[2, 2]))
    assert turn == pytest.approx(math.degrees(0.9), abs=6)
    middle = np.mean([v.pose[:3] for v in ours], axis=0)
    assert np.linalg.norm(apply(fit.transform, middle[None])[0] - [2.5, 1.5, 2.0]) < 0.2
    # The uncertainty covers what one rigid move leaves over.
    assert graph.vision_sigma(fit)[0] >= fit.stats["offM"] >= 0.05


def test_an_even_size_error_is_placed_and_a_large_leftover_is_not() -> None:
    live, base, seen = scans(EVEN)
    result = path_size.fit(live, base, solved(live, base, seen))
    assert result and result[0].automatic
    # The same error over a hall twice the size leaves the ends too far off.
    live, base, seen = scans(HALVES, size=2.0)
    result = path_size.fit(live, base, solved(live, base, seen))
    assert result and result[0].stats["offM"] > 0.25 and not result[0].automatic


def test_pairs_that_scatter_name_no_place() -> None:
    live, base, seen = scans(EVEN)
    found = solved(live, base, seen)
    rng = np.random.default_rng(4)
    stray: list[PhotoPair] = []
    for j, i, fit, a, b in found:
        move = graph.planar(*rng.uniform(-3, 3, 4).tolist())
        fit.transform = move @ fit.transform
        stray.append((j, i, fit, a, apply(move, b)))
    result = path_size.fit(live, base, stray)
    assert result is None or not result[0].automatic
    assert path_size.fit(live, base, found[:5]) is None


def test_agree_hands_over_the_pairs_it_solved(monkeypatch: pytest.MonkeyPatch) -> None:
    live, base, seen = scans(EVEN)
    place = {id(v): k for views in (live, base) for k, v in enumerate(views)}

    def correspond(a: View, b: View, _: Any) -> tuple[Array, Array]:
        _, x, y = np.intersect1d(seen[0][place[id(a)]], seen[1][place[id(b)]], return_indices=True)
        return a.xyz[x], b.xyz[y]

    monkeypatch.setattr("app.services.relocalize.correspond", correspond)
    pairs: list[PhotoPair] = []
    fit = agree(live, base, None, pairs)
    assert not fit or not fit.automatic  # why this module exists
    assert len(pairs) == len(solved(live, base, seen)) >= 40


def test_agree_places_a_tilted_scan_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """Moves never tilt. Flattened afterwards, the tilt moved the scan off its matches."""
    live, base, seen = scans(lambda t: 1 + 0 * t)
    place = {id(v): k for views in (live, base) for k, v in enumerate(views)}
    tilt = np.eye(4)
    c, s = math.cos(math.radians(1)), math.sin(math.radians(1))
    tilt[:2, :2] = np.array([[c, -s], [s, c]])
    for v in base:
        v.xyz, v.surface = apply(tilt, v.xyz), apply(tilt, v.surface)

    def correspond(a: View, b: View, _: Any) -> tuple[Array, Array]:
        _, x, y = np.intersect1d(seen[0][place[id(a)]], seen[1][place[id(b)]], return_indices=True)
        return a.xyz[x], b.xyz[y]

    monkeypatch.setattr("app.services.relocalize.correspond", correspond)
    pairs: list[PhotoPair] = []
    fit = agree(live, base, None, pairs)
    assert fit and fit.automatic
    assert fit.stats["tiltDeg"] == pytest.approx(1, abs=0.1), "judged by the tilt it found"
    assert np.allclose(fit.transform, graph.flatten(fit.transform))
    a, b = (np.concatenate([p[k] for p in pairs]) for k in (3, 4))

    def gap(transform: Array) -> float:
        return float(np.sqrt(((apply(transform, a) - b) ** 2).sum(1).mean()))

    assert gap(fit.transform) < 0.9 * gap(graph.flatten(rigid(a, b)))


@pytest.mark.parametrize("pictures", [True, False, TimeoutError])
def test_the_pictures_have_the_last_word(monkeypatch: pytest.MonkeyPatch, pictures: Any) -> None:
    live, base, seen = scans(EVEN)
    pairs = solved(live, base, seen)

    def confirms(*_: Any) -> bool:
        if isinstance(pictures, bool):
            return pictures
        raise pictures

    monkeypatch.setattr(place_check, "confirms", confirms)
    fit = graph._wrong_size(live, base, pairs, time.monotonic())
    assert bool(fit) is (pictures is True)


def test_only_the_same_picture_confirms() -> None:
    pose = [0.0, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0]
    a, b = (View.read(pose, base64.b64decode(observation(k)["patch"])) for k in (1, 2))
    assert place_check.confirms([a], [a], np.eye(4), math.inf)
    assert not place_check.confirms([a], [b], np.eye(4), math.inf)
    # `check` lets a pair with nothing to compare through; here it has to be a no.
    assert not place_check.confirms([a], [a], graph.planar(20, 0, 0, 0), math.inf)
    assert not place_check.confirms([], [a], np.eye(4), math.inf)
