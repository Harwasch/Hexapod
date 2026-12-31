"""Scoring a surface from photos alone, on a made-up slanted wall."""

from __future__ import annotations

import numpy as np
import pytest

import photo_judge
from photo_judge import View, misses, score

K = np.array([[800.0, 0, 320], [0, 800, 240], [0, 0, 1]])
WALL, FAR = np.array([0.2, 0.1, 1.0]), 2.0  # the wall: WALL . x = FAR


def turned(degrees: float) -> np.ndarray:
    a = np.radians(degrees)
    return np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])


def view(centre: tuple[float, float, float], degrees: float = 0) -> View:
    r = turned(degrees)
    return View(K, r, -r @ np.array(centre))


def wall_depth(camera: View, shift: float = 0) -> np.ndarray:
    x, y = np.meshgrid(np.arange(640.0), np.arange(480.0))
    rays = np.stack([x, y, np.ones_like(x)], -1) @ np.linalg.inv(camera.k).T
    centre = -camera.r.T @ camera.t
    return np.asarray((FAR - WALL @ centre) / (rays @ camera.r @ WALL) + shift)


def matched(a: View, b: View) -> np.ndarray:
    at = np.random.default_rng(3).uniform([150, 100], [500, 380], (400, 2))
    rays = np.column_stack([at, np.ones(400)]) @ np.linalg.inv(K).T @ a.r
    centre = -a.r.T @ a.t
    points = centre + rays * ((FAR - WALL @ centre) / (rays @ WALL))[:, None]
    seen = (points @ b.r.T + b.t) @ K.T
    return np.column_stack([at, seen[:, :2] / seen[:, 2:]])


A, B = view((0, 0, 0)), view((0.6, 0.05, 0), -14)


def test_the_true_surface_lands_on_every_match() -> None:
    found = misses(wall_depth(A), A, B, matched(A, B))
    assert np.nanmax(found.total_px) < 0.01
    said = score([found])
    assert said["within2px"] == said["within5mm"] == said["covered"] == 100


@pytest.mark.parametrize("shift", [0.004, -0.02])
def test_a_wall_too_near_or_far_is_a_shape_error_in_millimetres(shift: float) -> None:
    found = misses(wall_depth(A, shift), A, B, matched(A, B))
    assert np.nanmedian(found.shape_mm) == pytest.approx(1000 * shift, rel=0.05)
    assert np.nanmax(np.abs(found.camera_px)) < 0.05
    assert score([found])["within5mm"] == (100 if abs(shift) < 0.005 else 0)


def test_a_camera_out_of_place_is_not_blamed_on_the_wall() -> None:
    raised = View(K, B.r, B.t + np.array([0, 0.01, 0]))
    found = misses(wall_depth(A), A, raised, matched(A, B))
    assert np.nanmedian(np.abs(found.camera_px)) > 3
    assert np.nanmedian(np.abs(found.shape_px)) < 1


def test_a_hole_is_a_miss() -> None:
    depth = wall_depth(A)
    depth[:, :320] = 0
    whole = score([misses(wall_depth(A), A, B, matched(A, B))])
    holed = score([misses(depth, A, B, matched(A, B))])
    assert holed["matches"] == whole["matches"]
    assert holed["covered"] == pytest.approx(holed["within5px"]) and holed["covered"] < 70
    assert holed["within5mm"] < 70


def test_an_edge_is_not_blended_into_a_slope() -> None:
    depth = np.full((4, 4), 1.0)
    depth[:, 2:] = 3.0
    at = np.array([[1.4, 1.0], [1.6, 1.0], [-1.0, 1.0]])
    np.testing.assert_allclose(photo_judge.surface_depth(depth, at), [1.0, 3.0, np.nan])


def test_photos_from_one_spot_say_nothing_about_millimetres() -> None:
    still = view((0.002, 0, 0), -8)
    said = score([misses(wall_depth(A, 0.1), A, still, matched(A, still))])
    assert said["sharpMatches"] == 0 and said["within2px"] == 100
